"""CPU preparation for the direct backend. Input is a verified CIRCT + typed case."""
import json
import os
from pathlib import Path
import subprocess
import sys

from nexus._mlir import ir
from nexus._mlir.dialects import comb, hw, toir

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "runner"), str(ROOT / "experiments/current-nexus")]
from check_m6_vsim_replay import check_case


def require(condition, message):
    if not condition:
        raise ValueError(message)


def guard_payload(value, names, case):
    """A packed validity bit must follow the payload through each state update."""
    pending, seen, outputs = [value], set(), set()
    while pending:
        item = pending.pop()
        if item in seen:
            continue
        seen.add(item)
        for use in item.uses:
            op, pos = use.owner.operation, use.operand_number
            if op.name == "hw.output":
                name = names[pos]
                layout = case["output_layouts"][name]
                if layout["kind"] == "event":
                    layout = layout["payload"]
                fields = hw.StructType(item.type).get_fields()
                require(layout["kind"] == "maybe" and [n for n, _ in fields] == ["valid", "data"]
                        and str(fields[0][1]) == "i1"
                        and ir.IntegerType(fields[1][1]).width == layout["valid_bit"] == layout["width"] - 1,
                        f"X could be observable on {name}")
                outputs.add(name)
            elif ((op.name == "comb.mux" and pos in (1, 2))
                  or (op.name in ("seq.compreg", "seq.compreg.ce") and pos == 0)):
                require(op.result.type == item.type, "Maybe layout changed")
                pending.append(op.result)
            else:
                raise ValueError(f"unproven X path to {op.name}, operand {pos}")
    require(outputs, "missing typed Maybe output")
    return outputs


def discarded(use):
    """An enclosing mux never selects the inner false branch, even in a submodule."""
    mux = use.owner.operation
    if mux.name != "comb.mux" or use.operand_number != 2 or not list(mux.result.uses):
        return False
    valid = mux.operands[0]
    for ref in mux.result.uses:
        outer = ref.owner.operation
        if outer.name != "comb.mux":
            return False
        cond = outer.operands[0]
        if ref.operand_number == 1 and cond == valid:
            continue
        inv = getattr(cond.owner,"operation",None)
        if ref.operand_number != 2 or inv is None or inv.name != "comb.xor" or len(inv.operands) != 2:
            return False
        a,b = inv.operands
        other = b if a == valid else a if b == valid else None
        flag = getattr(getattr(other,"owner",None),"operation",None)
        if flag is None or flag.name != "hw.constant" or not ir.IntegerAttr(flag.attributes["value"]).value:
            return False
    return True


def resolve_invalid(source, case, ones=False, images=()):
    """Restrict specialization to X on the false arm of a verified Maybe constructor."""
    with ir.Context() as context, ir.Location.unknown():
        toir.register_dialect(context)
        module = ir.Module.parse(source, context=context)
        require(module.operation.verify(), "invalid source CIRCT")
        targets = []
        relocated = set()
        stack = [module.operation]
        while stack:
            op = stack.pop()
            if op.name == "sv.constantX":
                targets.append(op)
            if op.name == "seq.firmem" and "init" in op.attributes:
                init = str(op.attributes["init"])
                matches = []
                for image in images:
                    filename = str(ir.StringAttr.get(image["declared"]))
                    binary = str(image["path"].endswith(".bin")).lower()
                    for inline in ("true", "false"):
                        if init == f"#seq.firmem.init<{filename}, {binary}, {inline}>":
                            matches.append((filename, image["path"]))
                require(len(matches) == 1, f"missing or ambiguous memory resource: {init}")
                old, path = matches[0]
                op.attributes["init"] = ir.Attribute.parse(init.replace(old, str(ir.StringAttr.get(path)), 1))
                relocated.add(path)
            stack.extend(item.operation for r in op.regions for b in r.blocks for item in b.operations)
        outputs = set()
        specialize = []
        for x in targets:
            uses = list(x.result.uses)
            require(uses, "unused X")
            # Leave the proven dead arm intact for normal VSim optimization.
            if all(discarded(u) for u in uses):
                continue
            specialize.append(x)
            parent = x.parent
            require(parent.name == "hw.module" and parent.attributes["sym_name"].value == case["top"],
                    "X outside of the verified root")
            names = hw.ModuleType(parent.attributes["module_type"].value).output_names
            for use in uses:
                mux = use.owner.operation
                require(mux.name == "comb.mux" and use.operand_number == 2, "unguarded X")
                # LLVM div/rem on an invalid denominator may trap *before* the
                # outer select. Only change the divisor on the discarded arm.
                producer = getattr(mux.operands[1].owner, "operation", None)
                if producer is not None and producer.name in (
                        "comb.divu", "comb.modu", "comb.divs", "comb.mods"):
                    require(all(u.owner.operation == mux and u.operand_number == 1
                                for u in producer.result.uses), "unprotected div/rem use")
                    valid, divisor = mux.operands[0], producer.operands[1]
                    with ir.InsertionPoint(producer):
                        one = hw.ConstantOp(ir.IntegerAttr.get(divisor.type, 1)).result
                        producer.operands[1] = comb.MuxOp(valid, divisor, one, results=[divisor.type]).result
                users = list(mux.result.uses)
                require(users, "dead X mux")
                for sink in users:
                    pack = sink.owner.operation
                    require(pack.name == "hw.struct_create" and len(pack.operands) == 2 and
                            sink.operand_number == 1 and pack.operands[0] == mux.operands[0],
                            "invalid branch does not share its Maybe valid bit")
                    outputs.update(guard_payload(pack.result, names, case))
        for x in specialize:
            with ir.InsertionPoint(x):
                replacement = hw.ConstantOp(ir.IntegerAttr.get(x.result.type, -1 if ones else 0))
            x.result.replace_all_uses_with(replacement.result)
            x.erase()
        require(module.operation.verify(), "invalid specialized CIRCT")
        require(relocated == {image["path"] for image in images}, "unused memory resource")
        return str(module) if specialize or images else source, sorted(outputs)


def prepare(folder, ones=False):
    folder = folder.resolve()
    case = json.loads((folder / "case.json").read_text())
    source = folder / "source.circt"
    images = json.loads((folder/"memory-images.json").read_bytes())
    text, outputs = resolve_invalid(source.read_text(), case, ones, images)
    if outputs or images:
        source = folder / "specialized.mlir"
        source.write_text(text)
        if outputs:
            print("TYPED_INVALID", "ones" if ones else "zeros", outputs, flush=True)
    if "seq.initial(" in text:
        bridged = folder / "bridged.mlir"
        subprocess.run([sys.executable, "/vsim/bridge_nexus_seq.py", source, bridged], check=True)
        source = bridged
    subprocess.run(["/vsim/vsim-tool", source.name, "-top", case["top"], "-o", "design.ll",
                    "--out-runtime", "runtime.json"], cwd=folder, check=True,
                   env=dict(os.environ, LD_LIBRARY_PATH="/pin/lib"))
    require(not check_case(folder, "/opt/nexus-toolchain/bin/clang"), "CPU reference mismatch")


if __name__ == "__main__":
    prepare(Path(sys.argv[1]), "--ones" in sys.argv[2:])
