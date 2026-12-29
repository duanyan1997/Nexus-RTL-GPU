"""Replay an already compiled VSim design inside a GPU Slurm allocation."""

import argparse
import ctypes as c
import json
import math
import os
from pathlib import Path
import time
import uuid

from observable_bits import compare_rows


PTR = c.c_void_p
U32 = c.c_uint32
U64 = c.c_uint64
SIZE = c.c_size_t


class NoDeviceAtInit(RuntimeError):
    """The driver found no device before any simulation work could start."""


class Driver:
    def __init__(self, program):
        if not os.environ.get("SLURM_JOB_ID"):
            raise RuntimeError("CUDA replay requires a live server Slurm allocation")
        self.api = c.CDLL("libcuda.so.1")
        self.call("cuInit", [U32], 0)
        device = c.c_int()
        self.call("cuDeviceGet", [PTR, c.c_int], c.byref(device), 0)
        identity = (c.c_ubyte * 16)()
        self.call("cuDeviceGetUuid", [PTR, c.c_int], c.byref(identity), device)
        self.uuid = "GPU-" + str(uuid.UUID(bytes=bytes(identity)))
        self.context = PTR()
        self.call("cuCtxCreate_v2", [PTR, U32, c.c_int], c.byref(self.context), 0, device)
        self.module, self.kernel = PTR(), PTR()
        self.call("cuModuleLoad", [PTR, c.c_char_p], c.byref(self.module), os.fsencode(program))
        self.call("cuModuleGetFunction", [PTR, PTR, c.c_char_p], c.byref(self.kernel),
                  self.module, b"vsim_replay")

    def call(self, name, argtypes, *args):
        operation = getattr(self.api, name)
        operation.argtypes = argtypes
        result = operation(*args)
        if result:
            if name=="cuInit" and result==100:
                raise NoDeviceAtInit("cuInit failed with CUDA driver status 100")
            raise RuntimeError(f"{name} failed with CUDA driver status {result}")

    def replay(self, input_data, output_size, frames, instances, record_both):
        source, output = U64(), U64()
        begin, end = PTR(), PTR()
        self.call("cuMemAlloc_v2", [PTR, SIZE], c.byref(source), len(input_data))
        self.call("cuMemAlloc_v2", [PTR, SIZE], c.byref(output), output_size)
        self.call("cuEventCreate", [PTR, U32], c.byref(begin), 0)
        self.call("cuEventCreate", [PTR, U32], c.byref(end), 0)
        try:
            source_buffer = c.create_string_buffer(input_data)
            host_output = c.create_string_buffer(output_size)
            tick = time.perf_counter_ns()
            self.call("cuMemcpyHtoD_v2", [U64, PTR, SIZE], source, source_buffer,
                      len(input_data))
            uploaded = time.perf_counter_ns()
            values = [source, output, U32(frames), U32(instances), U32(record_both)]
            params = (PTR * len(values))(*(c.addressof(value) for value in values))
            threads = 32
            blocks = math.ceil(instances / threads)
            self.call("cuEventRecord", [PTR, PTR], begin, None)
            self.call("cuLaunchKernel", [PTR] + [U32] * 7 + [PTR] * 3,
                      self.kernel, blocks, 1, 1, threads, 1, 1, 0, None, params, None)
            self.call("cuEventRecord", [PTR, PTR], end, None)
            self.call("cuEventSynchronize", [PTR], end)
            elapsed = c.c_float()
            self.call("cuEventElapsedTime", [PTR, PTR, PTR], c.byref(elapsed), begin, end)
            before_download = time.perf_counter_ns()
            self.call("cuMemcpyDtoH_v2", [PTR, U64, SIZE], host_output, output, output_size)
            downloaded = time.perf_counter_ns()
            return host_output.raw, {"kernel_ms": elapsed.value,
                                      "upload_ns": uploaded - tick,
                                      "download_ns": downloaded - before_download}
        finally:
            for event in (begin, end):
                self.call("cuEventDestroy_v2", [PTR], event)
            for pointer in (source, output):
                self.call("cuMemFree_v2", [U64], pointer)

    def close(self):
        self.call("cuModuleUnload", [PTR], self.module)
        self.call("cuCtxDestroy_v2", [PTR], self.context)


def pack_frames(frames, descriptors):
    raw = bytearray()
    for frame in frames:
        if set(frame) != {port["name"] for port in descriptors}:
            raise ValueError("input frame does not match the runtime ports")
        for port in descriptors:
            value = frame[port["name"]]
            if type(value) is not int or not 0 <= value < 1 << port["width"]:
                raise ValueError(f"unknown or out-of-range input {port['name']}")
            raw.extend(value.to_bytes(port["bytes"], "little"))
    return bytes(raw)


def unpack_output(raw, outputs, instances, frames, warmup, record_both):
    stride = sum(port["bytes"] for port in outputs)
    stride_per_frame = stride * (2 if record_both else 1)
    if len(raw) != instances * frames * stride_per_frame:
        raise ValueError("truncated or extra GPU samples")
    batches = []
    for instance in range(instances):
        before, after = [], []
        index = instance * frames * stride_per_frame
        for frame in range(frames):
            for phase in ((before, after) if record_both else (after,)):
                if frame < warmup:
                    index += stride
                    continue
                values = {}
                for port in outputs:
                    end = index + port["bytes"]
                    values[port["name"]] = int.from_bytes(raw[index:end], "little")
                    index = end
                phase.append(values)
        batches.append({"before": before, "after": after})
    return batches


def checked(trace, expected, layouts, *, record_both=True):
    for phase in (("before", "after") if record_both else ("after",)):
        differences = compare_rows(trace[phase], expected[phase], layouts)
        if differences:
            raise ValueError(f"{phase}: {len(differences)} mismatches, first {differences[0]}")


def make_replicas(frames, warmup, instances, ports):
    if not frames or frames[0]["reset"] != 1:
        raise ValueError("staggered replay requires a frozen initial reset frame")
    return b"".join(pack_frames(
        [frames[0]] * (warmup + offset) + frames + [frames[-1]] * (instances - 1 - offset),
        ports,
    ) for offset in range(instances))


def source_window(lane, offset, size):
    return {phase: rows[offset:offset + size] for phase, rows in lane.items()}


def write_wave(path, case, trace):
    ports = {"clk": 1, **case["inputs"], **case["outputs"]}
    ids = {name: f"p{i}" for i, name in enumerate(ports)}

    def values(out, timestamp, signals):
        print(f"#{timestamp}", file=out)
        for name, value in signals.items():
            bits = format(value, f"0{ports[name]}b")
            print(f"{bits}{ids[name]}" if len(bits) == 1 else f"b{bits} {ids[name]}", file=out)

    with path.open("w", encoding="ascii") as out:
        print("$timescale 1ns $end\n$scope module top $end", file=out)
        for name, width in ports.items():
            print(f"$var wire {width} {ids[name]} {name} $end", file=out)
        print("$upscope $end\n$enddefinitions $end", file=out)
        values(out, 0, {"clk": 0, **case["frames"][0]})
        if case["reset_warmup"]:
            values(out, 1, {"clk": 1})
            values(out, 2, {"clk": 0})
        for cycle, (frame, before, after) in enumerate(zip(case["frames"], trace["before"],
                                                           trace["after"], strict=True)):
            values(out, 10 * (cycle + 1), {"clk": 0, **frame})
            values(out, 10 * cycle + case["pre_sample_phase"], before)
            values(out, 10 * (cycle + 1) + 5, {"clk": 1})
            values(out, 10 * cycle + case["gpu_sample_phase"], after)
        values(out, 10 * (len(case["frames"]) + 1), {"clk": 0})


def run(folder, output, expected_uuid, repeats, single=False, sweep=None):
    warmups = 1
    if sweep:
        spec = json.loads(sweep.read_bytes())
        if single or spec["batch"] != [1, 2, 4, 8]:
            raise ValueError("invalid replica sweep")
        repeats, warmups = spec["timing"]["pairs"], spec["timing"]["warmups"]
    case = json.loads((folder / "case.json").read_text())
    runtime = json.loads((folder / "runtime.json").read_text())
    layouts = case["output_layouts"]
    expected = {"before": case["expected_pre"], "after": case["expected"]}
    frames = case["frames"]
    warmup = int(case["reset_warmup"])
    real = pack_frames([frames[0]] * warmup + frames, runtime["inputs"])
    held = pack_frames([frames[0]] * (warmup + len(frames)), runtime["inputs"])
    reset_expected = {phase: [rows[0]] * len(frames) for phase, rows in expected.items()}
    count = len(frames) + warmup
    output_size = count * sum(port["bytes"] for port in runtime["outputs"])
    output.mkdir(exist_ok=False)
    device = Driver(folder / "device.cubin")
    try:
        # Different valid histories will expose accidentally shared state across lanes.
        patterns = [real] if single else [real, held] * 4
        raw, _ = device.replay(b"".join(patterns), 2 * output_size * len(patterns),
                               count, len(patterns), True)
        traces = unpack_output(raw, runtime["outputs"], len(patterns), count, warmup, True)
        for index, trace in enumerate(traces):
            checked(trace, reset_expected if index % 2 else expected, layouts)
        negatives = [{"before": traces[0]["before"][:-1], "after": traces[0]["after"]}]
        if not single:
            negatives.append(traces[1])
        for invalid in negatives:
            try:
                checked(invalid, expected, layouts)
            except ValueError:
                pass
            else:
                raise ValueError("the checker accepted a wrong or truncated instance")
        (output / "traces.json").write_text(json.dumps(traces) + "\n")
        wave_begin = time.perf_counter_ns()
        write_wave(output / "trace.vcd", case, traces[0])
        waveform_write_ns = time.perf_counter_ns() - wave_begin

        results = []
        for instances in ((1,) if single else (1, 2, 4, 8)):
            stimuli = real if single else make_replicas(frames, warmup, instances, runtime["inputs"])
            parallel_count = count + instances - 1
            parallel_size = parallel_count * sum(port["bytes"] for port in runtime["outputs"])
            for record_both in (False, True):
                for index in range(repeats + warmups):
                    bytes_per_instance = parallel_size * (2 if record_both else 1)
                    raw, timing = device.replay(stimuli, bytes_per_instance * instances,
                                                 parallel_count, instances, record_both)
                    sampled = unpack_output(raw, runtime["outputs"], instances, parallel_count,
                                            warmup, record_both)
                    for lane, trace in enumerate(sampled):
                        checked(source_window(trace, lane, len(frames)), expected, layouts,
                                record_both=record_both)
                    if instances > 1 and index == 0:
                        try:
                            checked(source_window(sampled[0], 1, len(frames)), expected,
                                    layouts, record_both=record_both)
                        except ValueError:
                            pass
                        else:
                            raise ValueError("replica stimulus did not distinguish adjacent lanes")
                    if sweep and index == warmups and record_both:
                        (output / f"lanes-{instances}.bin").write_bytes(raw)
                    if index >= warmups:
                        results.append({"instances": instances, "record_both": record_both,
                                        "physical_frames": parallel_count, **timing})
        (output / "result.json").write_text(json.dumps({
            "gpu_uuid": device.uuid, "matched_m5_gpu": device.uuid == expected_uuid,
            "input_samples": len(frames), "reset_warmup": warmup,
            "target_cycles": case["target_cycles"], "waveform_write_ns": waveform_write_ns,
            "replica_pattern": "SINGLE" if single else "M5_STAGGERED",
            "compared_instances": len(patterns), "isolation_negative_cases": len(negatives),
            "samples": results,
        }, indent=2) + "\n")
        print(f"GPU_REFERENCE_PASS {folder.name} {device.uuid} frames={len(frames)}")
    finally:
        device.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("case", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--expected-gpu", required=True)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--single", action="store_true")
    parser.add_argument("--sweep", type=Path)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    run(args.case, args.output, args.expected_gpu, args.repeats, args.single, args.sweep)
