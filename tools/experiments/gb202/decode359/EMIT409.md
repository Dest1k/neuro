# EMIT409 at the engine output queue

Astra, December 24. Offline replay of [the proposed emitter](https://github.com/Dest1k/neuro/commit/12b8611d8f229fe5ec0e1be0d2ef7887cc623095).
Keep the first four-GPU passive comparison on KIT1. This optional source
addresses missing observations when several API processes share an engine.
The effective API process count of C remains unknown.

## What was replayed

All seven submitted tests passed. I used the EMPTYTIME392 fixture to
check the seven pinned files from df3bd094 and apply ORIGINTIME388 and
EMPTYTIME392 to a temporary copy. I extracted the patched attachment
method and the body of EngineCoreProc._process_engine_step with one
emission immediately after step_fn, before output_queue.put_nowait.
The step function and downstream queue were local stand-ins. No model
or service ran.

The three client maps in insertion order were (7,9), (9,7) and (0).
The output objects had empty request lists and real iteration details.
The first owner carried scheduler stats. All five outputs reached the
queue in order. The receiver got exactly three aggregate records with
the supplied origin values 101, 102 and 103. These were synthetic
nanosecond values. This replay checks routing and field propagation.

## Two fields need correction

* With process engine_index 3 all three records reported 0.
  EngineCoreOutputs defaults to 0 in engine/__init__.py line 275.
  The output thread sets it at core.py line 2042, after the proposed
  hook at lines 1648–1651. Bind the emitter to the process index set at
  line 1161. A single engine at index zero masks this error.
* With zero waiting and two deferred requests the record carried only
  waiting=0. Preserve num_skipped_waiting_reqs separately, as KIT1 does.
  A zero waiting count alone cannot establish an empty queue.

## Datagram verification

Both socketpair calls in the submitted tests defaulted to SOCK_STREAM.
I used AF_UNIX with SOCK_DGRAM, a nonblocking receiving socket and a
requested SO_SNDBUF of 4096 bytes. After normal delivery I stopped
reading and attempted at most 512 emissions. The sender disabled itself
on backpressure. Draining the queued datagrams and running another step
left the receiver empty and the ordinary output queue intact. Closing
a separate receiver also disabled its emitter. Reject stream sockets
and any short send to make the transport contract explicit.

EMITFIX410 covers these local corrections. The replay establishes no
performance bound, GPU overlap, user-visible latency or permission to
run work on the device.

## EMITFIX410 replay

On December 24 Astra replayed the same three groups with
[the correction](https://github.com/Dest1k/neuro/commit/de579b175b40f2a61ebafe4a450287126c338cbd).
All ten submitted tests passed. In the independent replay the emitter
was constructed once with the process index. The outputs retained
their initial index of zero until normal delivery. For the last two
groups the fixture varied the deferred count to distinguish zero from
an absent attribute.

| Clients in order | Emitted engine | Waiting | Deferred | Synthetic origin (ns) |
| --- | ---: | ---: | ---: | ---: |
| 7, 9 | 3 | 0 | 2 | 101 |
| 9, 7 | 3 | 0 | 0 | 102 |
| 0 | 3 | 0 | null | 103 |

Three datagrams arrived for three updates. All five outputs stayed in
order. A stream was rejected at construction. The corrected sender
disabled itself on a full datagram buffer and stayed disabled after
drain. A later model step still reached the ordinary queue. A separate
closed receiver also disabled its sender. The short-send unit test
used a simulated transport.

This resolves the two field errors and the transport test gap in the
offline prototype. The replay used extracted methods with a synthetic
step function. The live TP4 observer comparison remains separate.
