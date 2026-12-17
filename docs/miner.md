# Personal miner

`neuro-miner` is a separate executable. It reuses the Coordinator, the real
Rust proof and, when CUDA is enabled, `compute_cuda` on the fed6515 kernel.
The replay client and `neuro.search_journal.v1` stay unchanged. Production
state is `MinerLedger` (`neuro/miner-ledger/frame/v1`), a single hashed
checkpoint. A torn tail fails closed. Spent attempt indexes and an intent
without a response are not sent again.

The work loop is one compute thread and one network thread. The result queue
holds at most two shares. Intent is durable before the first submit byte.
A dropped connection marks an unanswered intent uncertain and does not resend
it. `hs` on submit is 0. The authorize and submit lines follow the donor
dialect: `mining.authorize`, `mining.notify`, `mining.submit`, and optional
top-level `type:"v2"`. A Kryptex host appends `.worker` only when the wallet
has no dot. Matrix shape is local configuration, not a notify field.

`configs/miner.example.json` sets 1024×1024 and contains no pool, wallet or
worker. Observed proof fixtures are 128×128 and 128×256. A live 1024 pool
share has not been observed. The example is not an approved destination.

Windows Schannel verifies the chain and the server name. A Linux build
without OpenSSL headers refuses TLS instead of skipping that check. Plain
TCP resolves only the configured host. Loopback replay remains no-DNS.

The console prints checked attempts per second and tiles per second. Those
rates are control measurements, not pool hashrate. Root `README.md` stays
empty. The Windows instruction is `packaging/windows/ИНСТРУКЦИЯ.txt`.
Private `miner.local.json` is gitignored. The package does not register
autostart and does not replace another miner.
