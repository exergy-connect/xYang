# Micro-root bootstrap context

[`micro-root-context.yang`](micro-root-context.yang) is the micro-root bootstrap
context model. [`report.flat`](report.flat) is a report captured from a QEMU boot, with the logical CPU fields grouped.
It includes CPU, NUMA, GPU, and network observations, including the gateway,
DNS server, interface MTU, link speed, and TCP handshake RTT to the bootstrap
server.

Run from the xYang repository root:

```sh
xyang validate --input-format flat --format json \
  examples/micro-root-context/micro-root-context.yang \
  examples/micro-root-context/report.flat
```

```json
{"valid": true, "errors": []}
```

A line can assign one leaf or group several direct fields under a shared
prefix. The sample uses
`cpu.logical-cpu.0={"apic":0,"node":0,"socket":0,"core":0,"running":true}`.
The `0` in the path supplies the list key. The model imports `xyang-transform` from xYang and uses
`xt:mandatory-by-default` to require leaves unless explicitly marked optional.
