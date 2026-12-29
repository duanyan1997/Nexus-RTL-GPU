"""Capture public Nexus calls, then independently check the complete two-phase RTL trace."""
import copy
import importlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import traceback
from unittest.mock import patch

import nexus
from nexus.backend.verilog import VerilogBackend
from nexus.simulation.session import SimSession
from design_files import load_design, relocate
from observable_bits import compare_rows
from reference_tool import integer_division_requirements, sha
from runtime_policy import runtime_fingerprint
from source_reference import capture_reference
from stimulus_adapter import derive_case

SUITE = Path(__file__).with_name("suite.json")
HERE = Path.cwd()


def save(path, obj):
    path.write_text(json.dumps(obj, indent=2) + "\n")


def named_arrays(module):
    """Provide named intermediate nets after Nexus finishes verifying and retiming."""
    from nexus._mlir import ir
    from nexus._mlir._mlir_libs import _nexus
    from nexus._mlir.dialects import hw
    lower = _nexus._run_pipe_lowering_pipeline
    count = 0

    def insert(m):
        nonlocal count
        lower(m)
        for op in m.body.operations:
            if op.operation.name != "hw.module":
                continue
            body = op.operation.regions[0].blocks[0]
            ops = list(body.operations)
            for field, after in zip(ops, ops[1:]):
                if field.operation.name != "hw.struct_extract" or not hw.ArrayType.isinstance(field.result.type):
                    continue
                src = field.result
                uses = list(src.uses)
                name = f"nexus_array_ref_{count}"
                with ir.InsertionPoint(after), ir.Location.unknown():
                    sym = ir.Attribute.parse(f"#hw<innerSym@{name}>")
                    wire = hw.WireOp(src, name=name, inner_sym=sym, results=[src.type]).result
                for use in uses:
                    use.owner.operation.operands[use.operand_number] = wire
                count += 1
        if not count or not m.operation.verify():
            raise ValueError("failed to expose array fields for four-state reference")

    # This callback is local to an isolated, single-threaded export process.
    with patch.object(_nexus,"_run_pipe_lowering_pipeline",insert):
        text = VerilogBackend().emit(module, simulation=True)
    return text,count



def source(folder, top, design, calls, *, raw=None, request=None):
    if not calls:
        raise ValueError("no stimulus")
    # Public API recordings have no drains. Explicit stimulus bundles already contain them.
    if request is None:
        request = dict(target_cycles=len(calls), reset_warmup=bool(calls[0]["reset"]))
        calls = calls + [calls[-1]] * 2
    case, choices = derive_case(top, calls, request)
    case["gpu_sample_phase"] = 17
    raw, images = relocate(raw or VerilogBackend().emit(design.circt, simulation=True), folder)
    (folder/"raw.sv").write_text(raw)
    (folder/"source.circt").write_text(str(design.circt))
    save(folder/"memory-images.json", images)
    save(folder/"inactive.json", choices)
    req = integer_division_requirements(design.circt)
    registry = Path("/study/runner/iverilog-tool.json")
    prefix = json.loads(registry.read_bytes())["container_prefix"]
    tools = {k: f"{prefix}/bin/{k}" for k in ("iverilog", "vvp")}
    ref = dict(compiler=[tools["iverilog"]], runtime=[tools["vvp"]], tools=tools,
               metadata=dict(source="IVERILOG", profile="IVERILOG13_WIDE_DIV_FIXED_FOUR_STATE",
                             registry_sha256=sha(registry), requirements=req))
    save(folder/"tools.json", {k:dict(path=p, sha256=sha(p)) for k,p in tools.items()})
    save(folder/"reference-backend.json", ref["metadata"])

    def run(cmd, log, seconds=180):
        with (folder/log).open("xb") as stream:
            subprocess.run(cmd, cwd=folder, stdout=stream, stderr=subprocess.STDOUT, check=True, timeout=seconds)

    try:
        try:
            return capture_reference(case, folder, ref, run)
        except subprocess.CalledProcessError:
            error = folder/"reference-source-build.log"
            if "Array/part index expressions must be constant here" not in error.read_text():
                raise
            # Keep the unmodified emission and rejection alongside the named-wire reference.
            stock = folder/"stock"
            stock.mkdir()
            for file in ("raw.sv","reference-source.v","reference-source-build.log"):
                (folder/file).rename(stock/file)
            text, count = named_arrays(design.circt)
            text, resources = relocate(text,folder)
            if resources != images or (folder/"source.circt").read_text() != str(design.circt):
                raise ValueError("reference export changed source or resources")
            (folder/"raw.sv").write_text(text)
            ref["metadata"].update(named_array_wires=count, stock_sha256=sha(stock/"raw.sv"))
            save(folder/"reference-backend.json",ref["metadata"])
            return capture_reference(case, folder, ref, run)
    finally:
        (folder/"reference-source.vvp").unlink(missing_ok=True)


def record(test, top, folder):
    calls, samples, sessions = [], [], []

    class Recorder(SimSession):
        def __init__(self, module, **kw):
            if module is not top or sessions:
                raise ValueError("expected one registered top in a single simulation session")
            super().__init__(module, **kw)
            sessions.append(self)

        def __call__(self, *args, **kw):
            bound = self.__signature__.bind(*args, **kw)
            bound.apply_defaults()
            value = super().__call__(*args, **kw)
            calls.append(copy.deepcopy(dict(bound.arguments)))
            samples.append(self.last_sampled_outputs.copy())
            return value

    with patch.object(nexus, "sim", Recorder):
        test()
    dut, = sessions
    pre = set(dut.simulation_manifest()["preclock_outputs"])
    save(folder/"api.json", dict(simulator=dut.simulator, preclock=sorted(pre), samples=samples))
    case = source(folder, top, dut.build_result, calls)
    public = [{name:case["expected_pre" if name in pre and not f["reset"] else "expected"][i][name]
               for name in case["outputs"]} for i,f in enumerate(case["frames"][:-2])]
    delta = compare_rows(samples, public, case["output_layouts"])
    if delta:
        raise ValueError(f"public Nexus response disagrees with raw RTL: {delta[0]}")
    save(folder/"case.json", case)
    return len(calls)


def checked_project(name):
    from hashlib import sha256
    project = Path("/examples") / name
    spec = json.loads(SUITE.read_bytes())["projects"][name]
    files = {p.relative_to(project).as_posix():sha(p) for p in project.rglob("*")
             if p.is_file() and p.suffix in (".py",".cpp",".h",".bin",".hex",".c")
             and not set(p.parts) & {"build","__pycache__"}}
    if sha256(json.dumps(files,sort_keys=True).encode()).hexdigest() != spec["source_digest"]:
        raise ValueError(f"{name} source drift")
    return project, spec["entry"]


def project_top(name, scale):
    project, (mod, symbol, *arg) = checked_project(name)
    sys.path.insert(0, str(project.parent if "." in mod else project))
    os.chdir(project)
    module = importlib.import_module(mod)
    entry = getattr(module, symbol)
    if name == "slc3":
        if module.BootImage.file != arg[0]:
            raise ValueError("BootImage changed")
        return entry[module.BootImage]
    if not arg:
        return entry
    if arg[0] != "factory":
        return entry[scale or arg[0]]
    if not scale:
        return entry()
    if name == "video_pipeline":
        return entry(module.VideoConfig(*scale))
    param = {"blocking_cache":"sets", "multi_bank_gather":"banks",
             "descriptor_dma":"credits","axi4_lite_csr":"depth"}[name]
    kw = {param:scale}
    if param in ("sets","banks"):
        kw = dict(geometry=module.Geometry(**kw))
    return entry(**kw)


def video(name, scale, top):
    if name == "vga_to_hdmi":
        from vga_check import workload, decode_serial, LATENCY
        drives, expected, words, frames = workload(LATENCY[scale])
        ports = ("rgb","hsync","vsync","de","pixel_valid","reset")
        calls = [dict(zip(ports, row, strict=True)) for row in drives]
        case = source(HERE, top, nexus.build(top), calls)
        pins = [row["out"] for row in case["expected_pre"][:len(drives)]]
        if pins != expected:
            raise ValueError(f"TMDS mismatch at {next(i for i,(a,b) in enumerate(zip(pins,expected)) if a!=b)}")
        decode_serial(pins, words, frames)
        checked = sum(map(len,frames))//3
    else:
        from cocotb_driver import pack_rgb, sobel_reference
        width,height = scale
        stride, delay = width+2, 5
        blank = dict(rgb=0,x=0,y=0,frame_id=0,raster_valid=False,reset=False)
        calls = [dict(blank,reset=True)] * (2*stride+delay+4)
        due = {}
        for f in range(2):
            frame = [[((13*x+7*y+f*101)%256, (x^y^f)*37%256, (3*x+y+f*11)%256)
                      for x in range(width)] for y in range(height)]
            model = sobel_reference(frame)
            for y in range(height+2):
                for x in range(stride):
                    if x>=2 and y>=2:
                        a,b = x-2,y-2
                        pixel = pack_rgb(model.rgb[b][a]) << 12 | model.magnitude[b][a]
                        pixel = pixel << 1 | model.edge[b][a]
                        for field in (a,b,f):
                            pixel = pixel << 16 | field
                        due[len(calls)+delay] = pixel << 1 | 1
                    rgb = pack_rgb(frame[y-1][x-1]) if 0<x<=width and 0<y<=height else 0
                    calls.append(dict(blank,rgb=rgb,x=x,y=y,frame_id=f,raster_valid=True))
        calls.extend([blank]*(delay+2))
        case = source(HERE, top, nexus.build(top), calls)
        checked = 0
        for i,row in enumerate(case["expected_pre"]):
            word = row["out"]
            if bool(word&1) != (i in due) or (i in due and word != due[i]):
                raise ValueError(f"Sobel mismatch at {i}: {word} versus {due.get(i)}")
            checked += word&1
        if checked != 2*width*height:
            raise ValueError("incomplete images")
    save(HERE/"pixels.json",dict(project=name, config=scale, pixels=checked, calls=len(calls)))
    save(HERE/"case.json",case)
    print("PIXELS_PASS",name,scale,checked,flush=True)



def rv64(top):
    """Keep the original RV64IMA program, memory and register checks in the live host."""
    import tempfile
    design = nexus.build(top)
    ports = [p.name for p in top.inputs] + ["reset"]
    driver = Path("sim_main.cpp").read_text()
    trace = '  std::cout << "PRE"' + ''.join(f' << " " << +cpu.{k}' for k in ports)
    trace += ';\n  for (int i=0; i<7; ++i) std::cout << " " << cpu.out[i];\n  std::cout << std::endl;\n'
    tick, reset = "  cpu.clk = 1;", "  cpu.reset = 1;"
    if driver.count(tick) != 1 or driver.count(reset) != 1:
        raise ValueError("RV64 harness changed")
    driver = driver.replace(tick,trace+tick).replace(reset,reset+
        " cpu.clk = 0; cpu.eval(); cpu.clk = 1; cpu.eval(); cpu.clk = 0; cpu.eval();")
    (HERE/"driver.cpp").write_text(driver)
    raw = VerilogBackend().emit(design.circt, simulation=True)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp/"cpu.sv").write_text(raw)
        with (HERE/"verilator.log").open("wb") as log:
            subprocess.run(["verilator","--cc","--exe","--public-flat-rw","--top-module","cpu",
                            "--build","-j","2","cpu.sv",HERE/"driver.cpp"],cwd=tmp,
                           stdout=log,stderr=subprocess.STDOUT,check=True,timeout=240)
        output = subprocess.check_output([tmp/"obj_dir/Vcpu"],text=True,cwd=tmp,timeout=60)
    (HERE/"driver.log").write_text(output)
    if "RV64IMA pipeline test passed" not in output:
        raise ValueError("RV64 driver failed")
    calls, expected = [], []
    for line in output.splitlines():
        if line.startswith("PRE "):
            nums = list(map(int,line.split()[1:]))
            calls.append(dict(zip(ports, nums[:-7], strict=True)))
            expected.append(sum(x << (32*i) for i,x in enumerate(nums[-7:])))
    case = source(HERE, top, design, calls)
    if (HERE/"raw.sv").read_text() != raw or case["outputs"] != {"out":200} or (
            [r["out"] for r in case["expected_pre"][:-2]] != expected):
        raise ValueError("RV64 feedback inputs or bus outputs differ")
    save(HERE/"case.json", case)
    print("RV64_PASS",len(calls))



def axi(top):
    # Reuse the existing, independently checked 281-cycle wrapper stimulus.
    from check import INPUTS, parse_sample
    base = Path("/axi/campus-21e22d1c-b")
    stimulus, reference = base/"stimulus.txt", base/"reference-trace.txt"
    if (sha(stimulus) != "0a815830750ced46bc7076739575625ced256839737d94bd294b09d783f95a7f" or
        sha(reference) != "51dbec1e4727e70c7b2d80eb391d910f842a449ed9727e707ae69da8eba348cd"):
        raise ValueError("AXI fixture drift")
    calls, expected = [], []
    for i, (drive, answer) in enumerate(zip(stimulus.read_text().splitlines(),
                                            reference.read_text().splitlines(), strict=True)):
        pins = dict(zip(INPUTS, (int(v,16) for v in drive.split()), strict=True))
        calls.append(dict(reset=pins["RESET"],aw=pins["AWADDR"]<<3,w=pins["WDATA"]<<4|pins["WSTRB"],
            ar=pins["ARADDR"]<<3,aw_valid=pins["AWVALID"],w_valid=pins["WVALID"],ar_valid=pins["ARVALID"],
            b_ready=pins["BREADY"],r_ready=pins["RREADY"],status=pins["STATUS"],
            common_events=pins["COMMON_EVENTS"],fixture_status=[0]*3,fixture_events=[0]*3))
        row = parse_sample(answer,i)
        expected.append(dict(aw_ready=row["AWREADY"],w_ready=row["WREADY"],ar_ready=row["ARREADY"],
            b_valid=row["BVALID"],b=row["BRESP"],r_valid=row["RVALID"],r=row["RDATA"]<<2|row["RRESP"],
            control=row["CONTROL"],irq=row["IRQ"],
            fixture_result=sum(row[f"FIXTURE{k+1}"]<<(32*k) for k in range(3))))
    case = source(HERE,top,nexus.build(top),calls)
    if case["expected_pre"][:-2] != expected:
        raise ValueError("AXI pre-edge data differs from the frozen wrapper")
    save(HERE/"case.json",case)
    print("AXI_PASS",len(calls))



def scaled_fixture(name, scale, test, text):
    """Only adjust the host program. Require the registered factory with its other defaults."""
    if name in ("blocking_cache","multi_bank_gather"):
        geometry = importlib.import_module(name+".interfaces").Geometry
        g = geometry(**{("sets" if name=="blocking_cache" else "banks"):scale})
        test.SMALL = g
    else:
        from functools import partial
        test.configured = partial(test.configured, **{("credits" if name=="descriptor_dma" else "depth"):scale})
        if name=="descriptor_dma":
            return text
        from axi4_lite_csr.register_map import common_capabilities
        edits = {"0x4EF":hex(common_capabilities(queue_depth=scale))}
    if name=="blocking_cache":
        # Three lines must still alias the same set in a two-way cache.
        stride = g.sets*g.line_bytes
        edits = {"bytearray(4096)":f"bytearray({max(4096,3*stride)})",
                 "range(0, 384, 4)":f"range(0, {3*stride}, 4)",
                 "range(1000)":f"range({max(1000,32*g.sets)})"}
        for addr in (128,256):
            edits[f"access({addr})"] = f"access({addr//128*stride})"
            edits[f"^ {addr})"] = f"^ {addr//128*stride})"
    elif name=="multi_bank_gather":
        # The directed program drives two lanes. All remaining lanes must report MASKED.
        masked = sum(1 << (3*i) for i in range(2,g.lanes))
        conflict = 4*g.banks
        edits = {"0x020A0202":hex(g.geometry_word),
                 "assert actual == remaining.pop(sample[\"result_tag\"])":
                     "mask, valid, status, lanes, data = remaining.pop(sample[\"result_tag\"])\n"
                     f"                assert actual == (mask, valid, status, lanes | {masked}, data)",
                 "8: 0xABCDEF01":f"{conflict}: 0xABCDEF01",
                 "12, (0, 8)":"12, (0, %d)" % conflict,
                 "words[8]":f"words[{conflict}]",
                 "14, (32, 3)":f"14, ({4*g.banks+32}, 3)"}
    for old,new in edits.items():
        if old not in text:
            raise ValueError(f"host fixture changed: {old}")
        text = text.replace(old,new)
    return text


def bus_driver(name, scale):
    """Run the project's original cocotb assertions and record every core pin at PRE."""
    import pytest
    from types import SimpleNamespace
    from nexus.simulation.codec import decode_value, type_width

    tb = Path(f"tb_{name}.py")
    text = tb.read_text()
    test = importlib.import_module(f"{name}.test_{name}")
    if scale:
        text = scaled_fixture(name,scale,test,text)
    # Give both simulators the same unscored reset edge before the first measured tick.
    start = '        await Timer(5, unit="ns")'
    if text.count(start) != 2 or text.index(start) < text.index("async def tick("):
        raise ValueError("unrecognized host clock")
    warm = """        if not getattr(self, '_primed', False):
            self._primed = True
            assert not int(self.dut.ARESETn.value)
            self.dut.ACLK.value = 1
            await Timer(5, unit="ns")
            self.dut.ACLK.value = 0
            await Timer(5, unit="ns")"""
    tb.write_text(text.replace(start,start+"\n"+warm,1))
    shutil.copyfile(tb,HERE/tb.name)
    build, runner = nexus.build, test.get_runner
    captured = []

    def emit(top):
        design = build(top)
        raw = VerilogBackend().emit(design.circt, simulation=True)
        captured.append((top,design,raw))
        return SimpleNamespace(verilog=raw,program=design.program)

    def monitor(simulator):
        dut = runner(simulator)
        compile_rtl = dut.build
        def instrument(**kwargs):
            (top,_,_), = captured
            ports = [p.name for p in top.inputs] + ["reset"] + [p.name for p in top.outputs]
            wrapper = kwargs["sources"][-1]
            body = wrapper.read_text()
            if scale and name=="multi_bank_gather":
                body = importlib.import_module(name+".bench.emit").wrapper(top.name,test.SMALL)
            if (body.count("endmodule") != 1 or len(set(ports)) != len(ports)
                    or any(p.contract != "stream" for p in (*top.inputs,*top.outputs))):
                raise ValueError("expected one stream-only core")
            fmt = " ".join(["%h"]*len(ports))
            instance = "bridge" if name=="axi4_lite_csr" else "core"
            pins = ",".join(instance+"."+p for p in ports)
            watch = f'integer fd; initial fd=$fopen("{HERE}/bus.trace","w");\n'
            watch += f'always @(posedge ACLK) $fdisplay(fd,"BUS {fmt}",{pins});\n'
            wrapper.write_text(body.replace("endmodule",watch+"endmodule"))
            save(HERE/"ports.json",ports)
            kwargs["log_file"] = HERE/"verilator.log"
            return compile_rtl(**kwargs)
        dut.build = instrument
        return dut

    with patch.object(test,"get_runner",monitor),patch.object(nexus,"build",emit),pytest.MonkeyPatch.context() as mp:
        getattr(test,"test_generated_"+name)(HERE,mp)
    (top,design,raw), = captured
    ports = json.loads((HERE/"ports.json").read_bytes())
    rows = []
    for line in (HERE/"bus.trace").read_text().splitlines():
        marker,*values = line.split()
        if marker != "BUS":
            raise ValueError("malformed bus trace")
        rows.append(dict(zip(ports,(int(x,16) for x in values),strict=True)))
    first,*rows = rows
    if not first["reset"] or any(first[k]!=rows[0][k] for k in ["reset"]+[p.name for p in top.inputs]):
        raise ValueError("missing stable reset warmup")
    calls = [dict({p.name:decode_value(format(row[p.name],f"0{type_width(p.type)}b"),p.type)
                   for p in top.inputs},reset=bool(row["reset"])) for row in rows]
    case = source(HERE,top,design,calls,raw=raw)
    for i,(frame,answer,row) in enumerate(zip(case["frames"][:-2],case["expected_pre"][:-2],rows,strict=True)):
        if (frame | answer) != row:
            raise ValueError(f"core port mismatch at {i}: {set((frame|answer).items()) ^ set(row.items())}")
    save(HERE/"case.json",case)
    print("BUS_PASS",name,len(rows))


def exercise(name, scale):
    migrated = HERE.parent/"migrated"/name
    if migrated.is_dir():
        import pytest
        checked_project(name)
        os.chdir(migrated)
        if name == "slc3":
            sys.path.insert(0,str(migrated))
            from cpu import slc3, BootImage
            from test_slc3 import test_slc3_bubble_sort_through_public_outputs as sort
            with pytest.MonkeyPatch.context() as mp:
                return record(lambda:sort(mp),slc3[BootImage],HERE)
        sys.path.insert(0,str(migrated.parent))
        return bus_driver(name,scale)
    top = project_top(name, scale)
    if name == "RISCV":
        return rv64(top)
    if name == "axi4_lite_csr":
        return axi(top)
    if name in ("vga_to_hdmi","video_pipeline"):
        return video(name, scale, top)
    test = importlib.import_module("test_tiny_gpu" if name == "tiny_gpu" else "test_cocotb")

    def drive():
        if name == "tiny_tpu":
            test.test_transaction_timing_extrema_and_reset(scale)
        elif name == "fir_filter":
            test.test_streaming_history_signed_extremes_and_reset()
        elif name == "tiny_gpu":
            with nexus.sim(top, simulator="verilator") as dut:
                for seed in (0,17):
                    test.test_memory_waits_with_cocotb(dut, seed)
        elif name == "fft":
            with nexus.sim(top, simulator="verilator") as dut:
                config = scale, {1:6, 2:8}[scale], dut
                test.test_rtl_bubbles_long_idle_and_final_drain(config)
                test.test_rtl_reset_recovery_discards_pending_frames(config)
        else:
            raise ValueError("missing driver")

    print("API_AND_RTL_PASS", name, scale, record(drive, top, HERE), flush=True)


def compile_project(name, scale):
    import time
    sys.path.insert(0, "/study/direct_gpu")
    from prepare_rtl import require
    start = time.monotonic()
    top = project_top(name, scale)
    design = nexus.build(top)
    text = str(design.circt)
    (HERE/"source.circt").write_text(text)
    raw, images = relocate(VerilogBackend().emit(design.circt, simulation=True), HERE)
    (HERE/"raw.sv").write_text(raw)
    save(HERE/"memory-images.json",images)
    record = dict(top=top.name, circt=sha(HERE/"source.circt"), sv=sha(HERE/"raw.sv"),
                  rtl_bytes=len(raw.encode()), export_seconds=time.monotonic()-start)
    save(HERE/"export.json",record)
    ir = HERE/"source.circt"
    if "seq.initial(" in text:
        ir = HERE/"bridged.mlir"
        subprocess.run([sys.executable, "/vsim/bridge_nexus_seq.py", HERE/"source.circt", ir],check=True)
    subprocess.run(["/vsim/vsim-tool", ir, "-top", top.name, "-o", "design.ll",
                    "--out-runtime", "runtime.json"], cwd=HERE, check=True,
                   env=dict(os.environ, LD_LIBRARY_PATH="/pin/lib"))
    require((HERE/"design.ll").stat().st_size > 0, "empty LLVM")
    record.update(llvm_bytes=(HERE/"design.ll").stat().st_size, llvm=sha(HERE/"design.ll"),
                  total_seconds=time.monotonic()-start)
    save(HERE/"export.json",record)


def census(dataset, identity, suite):
    simulate = suite != "projects"
    results = {}
    jobs = [(name, None) for name in dataset["projects"]]
    jobs.extend((key.split(".")[0], value) for key,values in dataset["scales"].items() for value in values)
    if suite == "scale":
        key, value = sys.argv[2].split("=")
        if int(value) not in dataset["scales"][key]:
            raise ValueError("unregistered scale")
        jobs = [(key.split(".")[0],int(value))]
    elif suite == "systems":
        jobs = [(k,None) for k in ("blocking_cache","multi_bank_gather","descriptor_dma","slc3","RISCV","tiny_gpu","axi4_lite_csr")]
    elif simulate:
        jobs = [("fir_filter",None)] + [(k,v) for k,v in jobs if k in ("tiny_tpu","fft","vga_to_hdmi","video_pipeline") and v]
    for name, scale in jobs:
        label = name.lower() + ("-" + "x".join(map(str, scale if isinstance(scale,list) else [scale])) if scale else "")
        dst = HERE/label
        dst.mkdir()
        with (dst/"build.log").open("wb") as log:
            try:
                action = "exercise" if simulate else "one"
                result = subprocess.run([sys.executable, __file__, action, name, json.dumps(scale)], cwd=dst,
                                        stdout=log, stderr=subprocess.STDOUT, timeout=1500 if suite in ("systems","scale") else 600 if simulate else 300)
                code = result.returncode
            except subprocess.TimeoutExpired:
                code = "TIMEOUT"
        info = dst/"export.json"
        data = json.loads(info.read_bytes()) if info.exists() else {}
        stage = "LLVM" if code == 0 else ("VSIM_FAILED" if data else "EXPORT_FAILED")
        if simulate:
            stage = "DRIVER_AND_RTL_PASS" if code == 0 else "DRIVER_OR_REFERENCE_FAILED"
            if code == 0:
                data = dict(circt=sha(dst/"source.circt"), case=sha(dst/"case.json"))
        results[label] = dict(project=name, scale=scale, status=stage, code=code, **data)
        print(label, stage, data.get("rtl_bytes"), flush=True)
        save(HERE/("capture.json" if simulate else "census.json"), dict(identity=identity, suite=sha(SUITE), tests=results))
    if any(r["code"] for r in results.values()):
        sys.exit(1)



def main():
    dataset = json.loads(SUITE.read_bytes())
    identity = runtime_fingerprint("/study")
    if identity["compiler_variant"]["name"] != dataset["variant"] or identity["source_head"] != dataset["nexus"]:
        raise ValueError("Nexus version drift")
    if sys.argv[1:] == ["stimulus"]:
        from case_contract import load_stimulus
        request, files = load_stimulus(HERE/"user"/"stimulus.json")
        folder = HERE/"design"
        folder.mkdir()
        os.chdir(HERE/"user")
        frozen = {name:sha(path) for path,name in files}
        top = getattr(load_design(Path.cwd(),request["source"]),request["entry"])
        frames = getattr(load_design(Path.cwd(),request["stimulus_source"]),request["stimulus_entry"])
        case = source(folder,top,nexus.build(top),list(frames()),request=request)
        if frozen != {name:sha(path) for path,name in files}:
            raise ValueError("design or stimulus changed during export")
        save(folder/"case.json",case)
        save(HERE/"capture.json",dict(identity=identity,files=frozen,case=sha(folder/"case.json")))
        return
    if sys.argv[1:] in (["projects"], ["examples"], ["systems"]) or sys.argv[1:2]==["scale"]:
        return census(dataset, identity, sys.argv[1])
    if sys.argv[1:2] == ["exercise"]:
        return exercise(sys.argv[2], json.loads(sys.argv[3]))
    if sys.argv[1:2] == ["one"]:
        return compile_project(sys.argv[2], json.loads(sys.argv[3]))
    if sys.argv[1:] not in ([], ["holdout"]):
        raise ValueError("unknown capture mode")
    results = {}
    for file, group in dataset["upstream_holdout"].items():
        path = Path("/workspace/tests/Python")/file
        if sha(path) != group["sha256"]:
            raise ValueError(f"test drift: {path}")
        os.chdir(path.parent)
        for name, tests in group["tests"].items():
            for i, test in enumerate(tests):
                key = name if len(tests) == 1 else f"{name}-{i}"
                folder = HERE/key
                folder.mkdir()
                result = results[key] = dict(path=file, test=test, top=name)
                try:
                    module = load_design(path.parent, path.name)
                    n = record(getattr(module,test), getattr(module,name), folder)
                    result.update(status="API_AND_RTL_PASS", calls=n, circt=sha(folder/"source.circt"))
                except Exception as exc:
                    (folder/"error.log").write_text(traceback.format_exc())
                    result.update(status="FAILED", error=str(exc)[:400])
                print(key, result["status"], result.get("error", "")[:140], flush=True)
                save(HERE/"capture.json", dict(identity=identity, suite=sha(SUITE), tests=results))
    if not results or any(r["status"] != "API_AND_RTL_PASS" for r in results.values()):
        sys.exit(1)


if __name__ == "__main__":
    main()
