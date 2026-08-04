# Fresh experiment folders - the starting point for a new conduct

This appendix is the clean, pre-execution copy of the three experiment configuration
folders, ready for a repetition:

- `v01/` - small local engine
- `v02/` - large API engine
- `v03/` - self-reader

Each configuration contains only what exists before the first script runs: the conduct
scripts (`scripts/`), the fixed configuration (`config/`), the master knowledge bases the
ON condition clones from (`master/`), the machine-readable test-task definitions
(`test-tasks/`) and a blank environment-fix journal (`incident-journal.md`). At the root
sit `.env.example` (the researcher configuration template) and `load-config.ps1` (the
loader the scripts use to read the filled-in `.env`).

No credentials and no results are inside: nothing produced by an execution is present, and
every researcher supplies their own keys and paths through the `.env` file. The completed
artefacts of the original conduct are archived in Appendix D and stay untouched.

All instructions live in ONE place: the conduct guideline, Appendix C
(`HOW-TO-REPEAT.md`). It covers copying this folder to a local disk, the one-time `.env`
configuration (including the LM Studio API token) and the full step-by-step sequence.
Start there.
