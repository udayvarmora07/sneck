# Releasing as Sneck

Written 2026-12-13, updated 2026-12-27. Version 1.1.0 is ready on the branch `release/1.1.0`; nothing is published yet.
Steps marked **you** need your accounts or your decision.

## Until `sneck` is published

- **The repository is renamed.** The code and README point to `github.com/udayvarmora07/sneck` and its raw
  files.
- **The installers do not use PyPI yet.** While the name is unclaimed, anyone could publish a package under it, and
  installers that asked PyPI for `sneck` would install theirs. Since 2026-12-24 both install from GitHub `main` and
  refuse `--version`. The switch is `ON_PYPI` in `install.sh` and `$OnPyPI` in `install.ps1`; a test keeps them equal.
- This does not reserve the name. Someone who types `pip install sneck` is still at risk, so publish soon.

## Facts checked that day

- `sneck` is free on PyPI, TestPyPI and npm, and `github.com/udayvarmora07/sneck` is free.
- The published release is 1.0.2, under the earlier package name, with about 156 downloads in the last month.
  Version 1.1.0 is not out yet, so the new name can arrive with it.
- **A name cannot be reserved.** PyPI treats an empty package as name squatting (PEP 541), and a "pending
  publisher" on PyPI does not hold the name. npm forbids placeholder packages too. Only a real release takes it.
- npm is not needed: this is a Python project.
- GitHub redirects links, clones and pushes after a repository is renamed. Never create a new repository
  with the old name, because that breaks the redirects.

## Order

1. **You: trademark check.** Ask a trademark lawyer about "Sneck" for software, classes 9 and 42. The search so
   far found one dead US record for neck cushions. That is a first look, not clearance. Do this first, because
   the next steps make the name public.
2. **You: ask to use the agents' logos.** You chose the official icons on 2026-12-13. Anthropic and OpenAI say their
   logos need permission first (`branding/sneck/icons/README.md` has the rules and the contacts).
3. **Done: the GitHub repository is renamed** to `sneck`. PyPI's publisher setting in step 5 names it.
4. **Package name switched in the code (2026-12-22):** `pyproject.toml` (name and links), `install.sh`,
   `install.ps1` (they replace a 1.0.2 install), `check_package_data.py`, `tools/sbom.py`,
   `tools/verify_published.py`, `tools/verify_upgrade.py`, `.github/workflows/release.yml`, README, the tests,
   and the Python package folder. Open a pull request and wait for green checks.
5. **You: add the publishers.** On PyPI and TestPyPI, add a pending publisher for project `sneck`: owner
   `udayvarmora07`, repository `sneck`, workflow `release.yml`, environment `release` (PyPI) or `testpypi`
   (TestPyPI).
6. **Done (2026-12-27):** the README has no "next release" marks left, and the changelog has a dated 1.1.0 entry.
   If you tag on another day, change that date first.
7. **You: release from the branch, then move `main`.** The order matters: the new README says `uvx sneck`, so `main`
   must not carry it while someone else could still take the name.
   1. Put the tag `v1.1.0` on the last commit of `release/1.1.0` and push the tag. It publishes to TestPyPI, then
      PyPI, then checks the downloads and makes the GitHub release. **Nothing asks you again after the tag**, because
      the `release` environment has no required reviewer. Add yourself there first if you want that stop.
   2. When https://pypi.org/project/sneck/ shows 1.1.0, merge `release/1.1.0-after-pypi` into `main`. It is the same
      branch plus one commit that turns on `ON_PYPI` and `$OnPyPI`, so the installers use PyPI from then on.

   People who installed with the private-environment method already have a copy of `main` that says 1.1.0; they run
   the installer with `--uninstall` first.
8. **Point 1.0.2 users to `sneck`.** Publish one last release of the 1.0.2 package (named in the README under
   "Upgrading from 1.0.2") that only depends on `sneck` and says so on its page. It must ship **no commands and
   no Python package of its own**. Its PyPI publisher is a separate project setting. Keep the old project:
   deleting it would let someone else take the name. Decide first whether you want it at all: the rehearsal of
   2026-11-30 found that upgrading through such a package can leave broken commands behind. The README already tells
   1.0.2 users to uninstall and then install, which worked everywhere.
9. **You: the repository page.** After PyPI has 1.1.0, run these, or set the same under the gear next to "About":

   ```bash
   gh repo edit udayvarmora07/sneck --homepage https://pypi.org/project/sneck/ --description "See every copy of your SKILL.md skills across coding agents, find the ones that differ, and sync them. Local CLI and web UI, no telemetry."
   ```

   ```bash
   gh repo edit udayvarmora07/sneck --add-topic agent-skills,claude-code,claude-skills,codex,opencode,gemini-cli,cursor,antigravity,skill-md,coding-agents,ai-agents,developer-tools,cli,python,local-first
   ```

Steps 5 and 7 should happen on the same day. Until step 7 finishes, anyone could take `sneck` on PyPI.

## If `sneck` is taken before step 7

The package name, installers and README would have to go back to the 1.0.2 package name before anything is
pushed. The app, the command and the logo can still be Sneck.

## Sources

- https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/
- https://peps.python.org/pep-0541/
- https://docs.npmjs.com/policies/disputes
- https://docs.github.com/en/repositories/creating-and-managing-repositories/renaming-a-repository
