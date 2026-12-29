#include "llvm/IR/CallingConv.h"
#include "llvm/IR/Constants.h"
#include "llvm/IR/IRBuilder.h"
#include "llvm/IR/Instructions.h"
#include "llvm/IR/Intrinsics.h"
#include "llvm/IR/LLVMContext.h"
#include "llvm/IR/Module.h"
#include "llvm/IR/ReplaceConstant.h"
#include "llvm/IR/Verifier.h"
#include "llvm/IRReader/IRReader.h"
#include "llvm/Support/JSON.h"
#include "llvm/Support/MemoryBuffer.h"
#include "llvm/Support/SourceMgr.h"
#include "llvm/Support/raw_ostream.h"
#include "llvm/TargetParser/Triple.h"
#include "llvm/Transforms/Utils/Cloning.h"

#include <numeric>

using namespace llvm;

static void reject(const Twine &message) {
  report_fatal_error(message, false);
}

static SmallVector<uint64_t> readPortSizes(const json::Object &manifest,
                                            StringRef direction) {
  auto *ports = manifest.getArray(direction);
  if (!ports)
    reject("missing runtime ports: " + direction);
  SmallVector<uint64_t> sizes;
  for (const auto &port : *ports) {
    const auto *info = port.getAsObject();
    auto size = info ? info->getInteger("bytes") : std::nullopt;
    if (!size || *size <= 0)
      reject("invalid runtime port size");
    sizes.push_back(*size);
  }
  return sizes;
}

static bool isPureBuiltin(Intrinsic::ID id) {
  return id == Intrinsic::ctpop || id == Intrinsic::umin;
}

// A lookup table may share storage across lanes only if no pointer escapes
// and all accesses through the original pointer or a derived GEP are reads.
static bool readOnlyTree(const Value &ptr) {
  for (const auto *user : ptr.users()) {
    if (auto *load = dyn_cast<LoadInst>(user); load && load->isSimple())
      continue;
    if (!isa<GEPOperator>(user) || !readOnlyTree(*user))
      return false;
  }
  return true;
}

static DenseMap<Function *, Function *> makeInstanceFunctions(Module &module,
                                                            GlobalVariable &state) {
  SmallVector<Function *> original;
  DenseMap<Function *, Function *> replacements;
  auto *ptr = PointerType::getUnqual(module.getContext());
  for (auto &function : module) {
    // Only explicitly supported stateless intrinsics keep their LLVM ABI.
    if (isPureBuiltin(function.getIntrinsicID()))
      continue;
    if (function.isDeclaration() || function.isVarArg())
      reject("unsupported function in VSim runtime: " + function.getName());
    original.push_back(&function);
  }
  convertUsersOfConstantsToInstructions({&state});
  for (auto *function : original) {
    auto arguments = to_vector(function->getFunctionType()->params());
    arguments.push_back(ptr);
    auto *type = FunctionType::get(function->getReturnType(), arguments, false);
    auto *replacement = Function::Create(type, GlobalValue::InternalLinkage,
                                         function->getName() + ".instance", module);
    replacements[function] = replacement;
  }
  for (auto *function : original) {
    auto *replacement = replacements.lookup(function);
    ValueToValueMapTy mapping;
    for (auto &argument : function->args())
      mapping[&argument] = replacement->getArg(argument.getArgNo());
    auto *instance = replacement->getArg(replacement->arg_size() - 1);
    instance->setName("instance_state");
    SmallVector<ReturnInst *> returns;
    CloneFunctionInto(replacement, function, mapping,
                      CloneFunctionChangeType::LocalChangesOnly, returns);
    replacement->setLinkage(GlobalValue::InternalLinkage);
    replacement->addFnAttr(Attribute::AlwaysInline);
    for (auto &block : *replacement) {
      for (auto &op : make_early_inc_range(block)) {
        op.replaceUsesOfWith(&state, instance);
        auto *call = dyn_cast<CallInst>(&op);
        if (!call)
          continue;
        if (isPureBuiltin(call->getIntrinsicID()))
          continue;
        auto *callee = replacements.lookup(call->getCalledFunction());
        if (!callee)
          reject("unsupported call in VSim runtime");
        SmallVector<Value *> operands;
        for (Value *operand : call->args())
          operands.push_back(operand);
        operands.push_back(instance);
        auto *updated = IRBuilder<>(call).CreateCall(callee, operands);
        call->replaceAllUsesWith(updated);
        call->eraseFromParent();
      }
    }
  }
  return replacements;
}

static void emitKernel(Module &module, Function *step, Function *eval,
                       Constant *initialState, ArrayRef<uint64_t> inputSizes,
                       ArrayRef<uint64_t> outputSizes) {
  auto &ctx = module.getContext();
  IRBuilder<> b(ctx);
  auto *global = PointerType::get(ctx, 1);
  auto *generic = PointerType::getUnqual(ctx);
  auto *i32 = b.getInt32Ty();
  auto *i64 = b.getInt64Ty();
  auto *type = FunctionType::get(b.getVoidTy(), {global, global, i32, i32, i32}, false);
  auto *entry = Function::Create(type, GlobalValue::ExternalLinkage, "vsim_replay", module);
  entry->setCallingConv(CallingConv::PTX_Kernel);
  auto *start = BasicBlock::Create(ctx, "entry", entry);
  auto *init = BasicBlock::Create(ctx, "init", entry);
  auto *loop = BasicBlock::Create(ctx, "cycle", entry);
  auto *recordBefore = BasicBlock::Create(ctx, "record.before", entry);
  auto *discardBefore = BasicBlock::Create(ctx, "discard.before", entry);
  auto *after = BasicBlock::Create(ctx, "record.after", entry);
  auto *done = BasicBlock::Create(ctx, "done", entry);

  b.SetInsertPoint(start);
  auto *state = b.CreateAlloca(initialState->getType(), nullptr, "state");
  auto *nframes = b.CreateZExt(entry->getArg(2), i64);
  auto *instances = b.CreateZExt(entry->getArg(3), i64);
  auto *record = b.CreateICmpNE(entry->getArg(4), b.getInt32(0));
  const uint64_t inputStride = std::accumulate(inputSizes.begin(), inputSizes.end(), 0ull);
  const uint64_t outputStride = std::accumulate(outputSizes.begin(), outputSizes.end(), 0ull);
  auto *discard = b.CreateAlloca(b.getInt8Ty(), b.getInt64(outputStride), "discard");
  auto threadIndex = [&](StringRef reg) {
    auto function = module.getOrInsertFunction(("llvm.nvvm.read.ptx.sreg." + reg).str(),
                                               FunctionType::get(i32, false));
    return b.CreateZExt(b.CreateCall(function), i64);
  };
  auto *block = threadIndex("ctaid.x");
  auto *blockSize = threadIndex("ntid.x");
  auto *thread = threadIndex("tid.x");
  auto *instance = b.CreateAdd(b.CreateMul(block, blockSize), thread);
  b.CreateCondBr(b.CreateAnd(b.CreateICmpULT(instance, instances),
                              b.CreateICmpNE(nframes, b.getInt64(0))), init, done);

  b.SetInsertPoint(init);
  b.CreateStore(initialState, state);
  auto *baseFrame = b.CreateMul(instance, nframes);
  b.CreateBr(loop);
  b.SetInsertPoint(loop);
  auto *cycle = b.CreatePHI(i64, 2, "frame");
  cycle->addIncoming(b.getInt64(0), init);
  auto *frame = b.CreateAdd(baseFrame, cycle);
  auto *inputOffset = b.CreateMul(frame, b.getInt64(inputStride));
  auto *in = b.CreateGEP(b.getInt8Ty(), entry->getArg(0), inputOffset);
  auto *outputBytes = b.CreateSelect(record, b.getInt64(2 * outputStride),
                                     b.getInt64(outputStride));
  auto *outputOffset = b.CreateMul(frame, outputBytes);
  auto *out = b.CreateGEP(b.getInt8Ty(), entry->getArg(1), outputOffset);
  SmallVector<Value *> args;
  auto addPorts = [&](Value *base, ArrayRef<uint64_t> sizes) {
    uint64_t offset = 0;
    for (auto size : sizes) {
      auto *address = b.CreateGEP(b.getInt8Ty(), base, b.getInt64(offset));
      args.push_back(b.CreatePointerBitCastOrAddrSpaceCast(address, generic));
      offset += size;
    }
  };
  addPorts(in, inputSizes);
  auto callPhase = [&](Function *function, Value *base) {
    addPorts(base, outputSizes);
    args.push_back(state);
    b.CreateCall(function, args);
    args.resize(inputSizes.size());
  };
  b.CreateCondBr(record, recordBefore, discardBefore);
  b.SetInsertPoint(recordBefore);
  callPhase(step, out);
  b.CreateBr(after);
  b.SetInsertPoint(discardBefore);
  callPhase(step, discard);
  b.CreateBr(after);
  b.SetInsertPoint(after);
  auto *beforeBytes = b.CreateSelect(record, b.getInt64(outputStride), b.getInt64(0));
  auto *post = b.CreateGEP(b.getInt8Ty(), out, beforeBytes);
  callPhase(eval, post);
  auto *next = b.CreateAdd(cycle, b.getInt64(1));
  cycle->addIncoming(next, after);
  b.CreateCondBr(b.CreateICmpULT(next, nframes), loop, done);
  b.SetInsertPoint(done);
  b.CreateRetVoid();
}

// LLVM 21 NVPTX legalization can abort on e.g. trunc i136 -> store i129.
// Run after SROA. On little-endian targets the high padding bits of an
// integer store are unspecified. Zero them without touching another byte.
static void legalizeStores(Module &module) {
  const auto &layout = module.getDataLayout();
  if (!layout.isLittleEndian())
    reject("expected a little-endian device");
  // LLVM 23 upgrades LLVM 21 lifetime hints to its new one-argument ABI.
  // After optimization they can be dropped before returning to LLVM 21.
  for (auto &fn : make_early_inc_range(module)) {
    if (fn.getIntrinsicID() != Intrinsic::lifetime_start &&
        fn.getIntrinsicID() != Intrinsic::lifetime_end)
      continue;
    while (!fn.use_empty()) {
      auto *call = dyn_cast<CallInst>(fn.user_back());
      if (!call || call->getCalledFunction() != &fn)
        reject("unexpected lifetime intrinsic use");
      call->eraseFromParent();
    }
    fn.eraseFromParent();
  }
  for (auto &fn : module)
    for (auto &block : fn)
      for (auto &op : make_early_inc_range(block)) {
        auto *store = dyn_cast<StoreInst>(&op);
        if (!store)
          continue;
        auto *value = store->getValueOperand();
        auto *ty = dyn_cast<IntegerType>(value->getType());
        if (!ty || ty->getBitWidth() <= 64 || ty->getBitWidth() % 8 == 0)
          continue;
        if (!store->isSimple())
          reject("non-simple wide integer store");
        IRBuilder<> builder(store);
        auto *padded = builder.getIntNTy(layout.getTypeStoreSizeInBits(ty).getFixedValue());
        store->setOperand(0, builder.CreateZExt(value, padded));
      }
}

int main(int argc, char **argv) {
  if (argc != 3) {
    errs() << "Usage: lower_device INPUT.ll RUNTIME.json|--legalize-stores\n";
    return 2;
  }
  LLVMContext ctx;
  SMDiagnostic diagnostic;
  auto module = parseIRFile(argv[1], diagnostic, ctx);
  if (!module) {
    diagnostic.print(argv[0], errs());
    return 1;
  }
  // LLVM 23 adds this attribute when reading both the original design
  // and the optimized kernel. It cannot be serialized for LLVM 21.
  for (auto &function : *module)
    function.removeFnAttr(Attribute::NoCreateUndefOrPoison);
  if (StringRef(argv[2]) == "--legalize-stores") {
    legalizeStores(*module);
    if (verifyModule(*module, &errs()))
      return 1;
    module->print(outs(), nullptr);
    return 0;
  }
  auto manifestFile = MemoryBuffer::getFile(argv[2]);
  if (!manifestFile)
    reject("could not open VSim runtime manifest");
  auto manifest = json::parse((*manifestFile)->getBuffer());
  if (!manifest)
    reject(toString(manifest.takeError()));
  const auto *runtime = manifest->getAsObject();
  if (!runtime || runtime->getInteger("version") != 1)
    reject("unsupported VSim runtime manifest");
  auto inputSizes = readPortSizes(*runtime, "inputs");
  auto outputSizes = readPortSizes(*runtime, "outputs");
  auto *state = module->getGlobalVariable("vsim.memory_layout", true);
  if (!state || !state->hasInitializer())
    reject("expected one fixed-layout VSim state global");
  for (auto &global : module->globals()) {
    if (&global == state)
      continue;
    if (!global.hasLocalLinkage() || !global.hasInitializer() ||
        global.isThreadLocal() || !readOnlyTree(global))
      reject("mutable or escaping auxiliary global: " + global.getName());
    global.setConstant(true);
  }
  auto lookup = [&](StringRef name) {
    auto symbol = runtime->getString(name);
    auto *function = symbol ? module->getFunction(*symbol) : nullptr;
    if (!function || !function->getReturnType()->isVoidTy() ||
        function->arg_size() != inputSizes.size() + outputSizes.size() ||
        !all_of(function->args(), [](Argument &argument) {
          return argument.getType()->isPointerTy();
        }))
      reject("invalid VSim runtime ABI for " + name);
    return function;
  };
  auto *step = lookup("step");
  auto *eval = lookup("eval");
  auto *initial = state->getInitializer();
  auto functions = makeInstanceFunctions(*module, *state);
  emitKernel(*module, functions.lookup(step), functions.lookup(eval), initial,
             inputSizes, outputSizes);
  for (auto [original, instance] : functions)
    original->dropAllReferences();
  for (auto [original, instance] : functions)
    original->eraseFromParent();
  state->removeDeadConstantUsers();
  if (!state->use_empty())
    reject("VSim state still has a shared user after lowering");
  state->eraseFromParent();
  module->setTargetTriple(Triple("nvptx64-nvidia-cuda"));
  if (verifyModule(*module, &errs()))
    return 1;
  module->print(outs(), nullptr);
}
