# W01 independent review

This plan applies to synthetic two-player survival play on the accepted EK00 baseline
`eb649bd4c0517c102ba7ac74c5dcedce67d5474a`, tree `bbef46e9e098dc78058901bb0d9001127f426722`.
The reviewer owns the plan, draw, and read-only evidence checks. The runner owns player
input, process control, and capture. It may neither supply entropy nor nominate a case.

## Population and feasibility

The prior connected contracts are in EK00's `e2e/planks.py`, `e2e/sticks.py` and
`e2e/tableitems.py`. Restrict this trial to two full-batch, single-input inventory-grid
transformations with one material dependency, no remainders, and separate real stores.
Join those contracts on exact input and output identities.

| Input | Output | Left in the relay after the second operation |
|---|---|---|
| One oak log | Four oak planks | Depends on the consumer |
| Two oak planks | Four sticks | Two planks |
| Four oak planks | One crafting table item | Zero planks |

Other plank materials lack this exact qualified consumer. Multi-ingredient recipes,
stations, placement, harvesting, pre-existing intermediate stock, aliases, adjoining
double chests, and public or prerequisite bindings are excluded. The two orders of
the requested roles are legal. The selected material dependency determines which
result must actually be witnessed first. The assignment contains only player outcomes
and coordinates. It supplies neither an execution sequence nor a method identifier.

At height 201 the two input chests have horizontal coordinates (2,12) and (12,12).
The four empty output chests are at (4,12), (9,10), (9,12) and (14,12).
All must be reachable from a common open corridor. Require the recorded installed
yields, matching saved participants, and complete native proof of the leaves before
selection. Player B harvests four terrain logs with the client, donates two to the
prerequisite store and one to each offered input. A learns eight planks. B learns
four sticks and one table from those planks. A retains the planks grant and can use
the shared finishes. The three admissions exhaust the catalog. The initial catalog
was empty. World copies, loaded assets, and the eligibility record are frozen here.

## Selection and retention

Commit this directory before freezing the candidate. The draw subprocess checks the
prior review commit, baseline, clean checkout, verification release, installation,
runtime images, commands, configuration, asset, and stopped inventory. A mismatch or
missing observation precludes selection. Only after writing the freeze does it obtain
two independent 256-bit openings from the operating system. There is no seed argument.
Each indexes a fixed enumeration by HMAC-SHA256 with rejection sampling and a separate
domain. Two final goals × two listing orders × two source permutations × 24 destination
permutations give 192 paired assignments before exclusions. Replay reverses the listing
and changes every endpoint. A reserve cannot repeat either selected semantic request.

The reviewer writes both salted commitments before releasing the assignment on a private
pipe. The two openings stay outside game mounts and artifact paths in a runner-private
directory. The selected opening and case IDs become public at verification, including
failed executions. The reserve remains sealed until the runner is retired. It is never
used to replace an exposed case. No redraw or discretionary replacement is allowed.
A lost opening makes the run inconclusive. Carry all exposed IDs into the next plan's
exclusions and preserve failed or leaked cases as regressions. A changed freeze needs
fresh entropy. Any absent eligible sample leaves generality unproved.

## Evidence and controls

The independent reader uses only captured files. It validates the native trajectory at
each tick, including empty carrier, withdrawal, consumption, full output, deposit, relay
withdrawal and final surplus. It compares reach and identity, unrelated actors, player
stock, drops, endpoint slots, packet content, screenshots, saved Anvil chunks, the
checksummed job and grant logs, and the external request and socket observations.
Redacted live choices must reconstruct the exact child hashes, arguments and order of
the persisted body. Each physical gateway event must agree with those pins and the
native tick. The original submission receives two obligations once. The stopped-service
restart uses the same closure and fresh client and server processes.

On the denied twin A keeps a genuine local method but cannot see or invoke B's methods.
Also check the foreign command, unrestricted input, one incompatible installed yield,
and a repeated request after consumption. Require zero corresponding work and research.
Count learned body, new relation, and rebinding separately. A public relation contributes
zero new relation shapes. A missed window or a refusal on a required positive cannot pass.
The oracle result is only the W01 evidence gate. Other inherited suites remain required.

Run `python3 -m unittest discover -s e2e/ek/review` for synthetic checks. The grouped
runner invokes `review.py draw ROOT` once after acquisition and `review.py verify ROOT`
after play. The read-only `audit` operation rechecks an opened selection and its evidence.
