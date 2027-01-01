# little-whale-memory (vendored, MIT)

- Upstream: https://github.com/LiuFeng2026/little-whale-memory
- Version: **V2.0.2** (2026-12-19)
- Source file used here: `full-setup/scripts/memory.py`
- License: MIT (see `LICENSE-little-whale-memory-MIT.txt` alongside this file)
- Vendored on: 2026-12-27, via jsDelivr because direct GitHub access from this machine is unreliable.

`little_whale_memory.py` is an unmodified copy of upstream `memory.py` (L1 识海: fact nodes,
weights/decay, sparse tag graph, one-hop graph recall, consolidation). Our integration wraps it
with `../hub.py`; the upstream L2 weekly-digest workflow is not copied verbatim because Paopao's
real-time activity timeline needs a different write path. Upstream attribution is kept here and
in the generated memory documentation.
