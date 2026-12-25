# SSH transport during SERIES545

25 December 2026. A short loss of reachability affected multiple independent
SSH connections. The second recovery took longer because the previous
server session still occupied the reverse listener. The records do not
identify the device or software that first interrupted the path.

## Time correlation

Times are approximate Moscow time on the client clock. Cross-checks placed
the hypervisor about 22–23 seconds and the guest about 27 seconds behind
the clients. Durations between events on the same host use that host's
clock. The matching used the managed connection and server session records.
Only aggregate results appear here.

| Episode | Evidence from both ends | State of the experiment |
| --- | --- | --- |
| 16:26 | A telemetry read timed out. A separate forward reset at 16:26:42. The server recorded resets of the managed connection and three other connections within two seconds. The managed identity reconnected 13 seconds after its reset. | An operator check lost contact too. Reconciliation found no change to the stock model or gateway. No model load was in progress. |
| 18:13–18:15 | Telemetry timed out at 18:13:08. A separate forward reset twice. The server refused the reverse bind three times while the old session survived. It recorded the old session ending 55 seconds after the first rejection and a successful connection another 11 seconds later. The same Windows worker started the new SSH child at 18:15:18. | OBS was ready around 18:11:33. The guest completed the series locally, including requests during the interruption. The last OBS sample was around 18:14:56. Stock loading began around 18:15:51, after reconnection. |

An earlier episode is relevant if counting outages from the desktop.
After a resume around 15:36 and across a desktop reboot around 15:47,
the server logged 37 bind conflicts. An old transport timed out around
15:55. A connection succeeded five seconds later. This episode preceded
the afternoon trials. The reboot cannot explain the conflicts before it.

The VM averaged 4.01% CPU in the first incident minute and 4.44% and
4.41% in the second. Host CPU averaged 1.63%, 1.73% and 1.76%.
Mean traffic in either direction stayed below 0.5 Mbit/s on both during
those minutes. These minute averages cannot exclude a short stall.
No corresponding host kernel link event was found. No desktop wireless
disconnect or reboot was recorded during the two trial episodes.

The second trial changed the guest gateway around 17:49. The temporary
inference filter was in place from about 17:50 to 18:31. It covered guest
inference endpoints. The gateway returned to stock around 18:31–18:32.
No coincident change to host SSH filtering was found. The timing does
not establish that model loading, gateway switching or testing caused
the initial interrupt. Connected VPN status cannot verify each TCP flow.
The previous worker overwrote SSH errors on retry and task history was
disabled. The exact initiating fault remains unresolved.

## Recovery and verification

* The desktop tunnel is owned by a Windows boot task running independently
  of user logons. Existing connections recovered through the worker.
  A manual launch of the task during these incidents is not evident.
* The replacement preserves the existing destinations, loopback bindings,
  pinned host checks and intentional pause. It checks listener ownership
  and a SOCKS handshake, tolerates transient misses, backs retries off from
  two to eight seconds and records classified, rotating events. The task
  rejects concurrent starts. A single worker lock and a Windows job object
  scope cleanup to the managed child. SSH runs without a remote command.
* A separate system task exercised a real SSH connection with forwarding
  disabled and an injected failing health check. It detected persistent
  failure in 12.77 seconds after the first miss and reconnected in another
  3.80 seconds. These timings exclude a real network outage or a busy
  remote port. Live checks verified eight loopback listeners and the
  SOCKS round trip. A wrong process identity failed validation.
* The replacement is installed with the original permissions and a
  verified rollback copy. At 18:46 the original transport still served
  active clients. A verified one-time task waits for that child to exit
  naturally before changing the worker. A boot also picks up the new file.
  A live cutover has not yet been observed.
* The separate Linux forward runs under an enabled systemd user unit with
  lingering. Bounded connection attempts and SSH keepalives detect failed
  connections. The unit restarts after either a clean or abnormal exit.
  With alternate access verified and no clients on this forward, terminating
  its main process produced a new single loopback listener by the check
  8.27 seconds later. A duplicate start produced no extra listener.
* The server keeps its existing liveness checks. The account and network
  origin also carry other sessions. Changing their shared timeout or killing
  all users of the port would put unrelated access at risk. A stale remote
  listener can still delay a retry until the server releases it.

Recovery only reconnects transport. It cannot restore individual client
streams or replay commands. No in-flight operation was resubmitted.
The existing independent recovery path restored stock service.
All 44 [series responses](SERIES545.md) were delivered. The quality
decision remains separate from transport availability.
