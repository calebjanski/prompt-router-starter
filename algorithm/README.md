# The algorithm

rules.json holds every routing decision the hook makes. Nothing else decides.

## Signals and weights

A signal is one reading of the prompt's shape, scored 0.0 to 1.0: length, punctuation,
clause count, a word from a list.

    question_shape      a question mark, or an opening should, is, can, what, how
    progress_shape      "where are we on the members area"
    obligation_clauses  clauses carrying a rule: must, don't touch, due friday

Each skin names the signals it cares about with a weight, and scores the sum of
weight x signal. "progress_shape": 0.6 under sitrep carries that skin to 0.6 on one
clear progress question. A weight can also be an object, {"per_clause": 0.15, "min": 3,
"cap": 0.75}: 0.15 a clause, zero under 3 clauses, never above 0.75. threshold 0.35 is
the floor, and a prompt clearing nothing gets default_skin. tie_band 0.10 is how close
second place counts as a tie: both skins are named and the model picks from the talk.

## Force it

    /bluf /sitrep /receipt /board /minimal   the skin by name
    /e1 /e2 /e3 /e4 /e5                      the depth, E1 shortest to E5 deepest

The token goes at the END of the prompt and beats every score. Four bare words work
alone as a whole prompt: sitrep, receipt, board, go. They carry no slash, because a
prompt opening with one is Claude Code's own slash command.

    default sitrep     the house floor for this project, kept in .router/house.json
    default off        clear it

## classifier and proofs

"rules" decides on your machine, no model call, and is the default. "haiku" hands the
prompt to claude -p --model haiku and takes the skin it names, falling back to the rules
on any failure. That spends one Haiku call per prompt on your subscription, so it is off
unless you switch it on.

proofs.allow_prefixes is the Stop gate's list: pytest, python, git, grep, rg, ls, test,
node, npm test, curl to localhost. A proof outside it is stamped manual and never runs.
per_proof_seconds and total_seconds cap the run.

Change a number, retype the prompt.
