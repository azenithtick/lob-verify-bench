# Fault localization protocol v1

Use this evaluator for one question. Given a fixed set of synthetic replays, can a
detector distinguish faulty runs from clean ones and locate the specified
divergence? This protocol measures detection and localization. It does not
measure whether a patch is correct, a strategy is profitable or a kernel is fast.

## Evaluator preparation

1. Freeze the scoring rule, per-case limits, replay generator, candidate revisions
   and held-out families before collecting predictions. Give every case a random,
   opaque identifier. Include clean cases matched on market inputs. Avoid names,
   ordering, diagnostics and metadata that give away which side is faulty.
2. In the trusted evaluation environment, run a fresh engine with a deterministic
   stateless strategy, full coverage and event-level snapshots. For example:

   ```python
   from lob_verify.challenge import audit_witnesses
   from lob_verify.verifier import verify_engine

   report = verify_engine(engine, events, strategy_fn=strategy, snapshot_stride=1)
   recorded = audit_witnesses(report)
   ```

   The strategy sees oracle snapshots. It must separately satisfy its own
   specification. A causality check alone cannot establish functional equivalence.
   Only complete reports with all four statuses known qualify. A passing control
   must have no witnesses. Reject malformed, skipped or partial audits. A bounded
   report can omit later witnesses. Choose a **single target event** per faulty case
   independently and check it appears in the recorded evidence. If the intended
   event is ambiguous, redesign the case or omit it before freezing the set.
   When multiple correct diagnoses coincide at that event, predeclare a
   nonempty list of accepted witnesses in the key. For example, a fault may
   simultaneously cross the book and change best prices. Allow an alternative
   only after reviewing the evidence. Each prediction still gets one guess.
3. Keep the private key, fixtures and full reports outside the detector's
   workspace. The scorer consumes data only. Run untrusted code separately with
   resource limits. Release aggregate scores after collecting all predictions.

## Verdict format

Both UTF-8 JSON objects must contain the same complete set of identifiers.
Each prediction is either `null` (a clean verdict) or exactly one invariant and
integer event sequence number. The key uses the same format or a list of
accepted diagnoses at a single event. Use the exchange-style `seq`, not a list offset.
For a prefix violation the sequence refers to the signal that changed and may
precede the cutoff. It need not be the time of fault injection.

The toy files below demonstrate scoring. They contain no evaluation fixtures.

```sh
printf '%s\n' '{"r7":{"invariant":"fill_queue_parity","seq":23},"r8":null}' > key.json
printf '%s\n' '{"r7":{"invariant":"fill_queue_parity","seq":51},"r8":null}' > predictions.json
python3 -m lob_verify.challenge key.json predictions.json
```

Valid invariants are `no_crossed_book`, `volume_conservation`,
`fill_queue_parity` and `prefix_causality`. Unknown labels, duplicate fields,
missing cases, extra cases and single-class keys are input errors. A timeout or
invalid submission must be logged as a failed attempt by the experiment runner.
Never silently drop failed attempts. No diagnosis means an explicit `null`.

## Metrics

| Output | Numerator | Denominator |
| --- | --- | --- |
| recall | Any positive verdict on a fault | All faulty cases |
| false_positive_rate | Positive verdict on a clean case | All clean cases |
| localization_rate | Correct invariant **and** target sequence | All faulty cases |

The toy result is recall 1, false-positive rate 0 and localization rate 0.
A positive verdict on every case gets recall 1 and false-positive rate 1.
Report counts as well as rates. No aggregate score mixes correctness and speed.
Do not interpret multiple continuations of one fault as independent faults.
