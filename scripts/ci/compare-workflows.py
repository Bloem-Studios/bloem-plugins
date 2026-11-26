#!/usr/bin/env python3
"""Keep the Forgejo copies of this repository's workflows in step with the GitHub ones.

Bloem's CI is moving from GitHub Actions to Forgejo Actions. Until the move is done, both run: GitHub reads
.github/workflows and ignores .forgejo/workflows, and Forgejo reads only .forgejo/workflows once that directory
exists. Each Forgejo copy is generated from its GitHub workflow by the substitutions below, so the two can't drift.

    python3 scripts/ci/compare-workflows.py           # exit 1 when a copy differs from what the GitHub file gives
    python3 scripts/ci/compare-workflows.py --write   # regenerate the copies after editing a GitHub workflow

Edit the GitHub workflow, never the Forgejo copy, then run --write and commit both. A substitution that no longer
finds the text it expects fails the check too; then update this script along with the workflow. In order:

  1. A header comment saying where the copy comes from.
  2. Triggers: CI runs on main pushes only, and on no pull requests (shadow CI doubles the CI load). Other
     triggers stay unless an item below says otherwise.
  3. update-catalog.yml:
     - Forgejo has no repository_dispatch: after the cutover a plugin repository's release job starts the workflow
       through the dispatch API. repo and tag become optional, and a run without them is a dry run.
     - The updater gets no token: on Forgejo, github.token is Forgejo's token, which must never go to
       api.github.com. The updater reads public GitHub releases without one.
     - Two steps are added: one compares manifest.json and plugins.json with GitHub's at the same commit (a dry run
       fails unless both are byte-identical), and one keeps both files as the artifact "catalog".
     - The commit-and-push step runs only where the variable FORGEJO_PRIMARY is 'true', which stays unset until
       the cutover. It then pushes to this Forgejo repository with the job's own token, and the push mirror carries
       the commit to GitHub, which stays a public catalog (D1).
  4. runs-on: Bloem's self-hosted label set becomes the Forgejo runner's plain size label (bloem-job-medium becomes
     bloem-medium). ubuntu-latest stays: on Forgejo it is an alias of bloem-light.
  5. Each actions/setup-go step becomes a checkout of bloem-studios/ci-actions with the CI bot's token
     (FORGE_CI_TOKEN) and that repository's go action, run by path, with the same inputs. The action runs
     actions/setup-go v6 and, unless private-modules is 'false', fetches github.com/Bloem-Studios/* from Forgejo as
     the CI bot, with GOPRIVATE set. Forgejo can't run a private action by URL: the runner clones it with the job's
     own token, which can't read other repositories.
  6. actions/upload-artifact becomes Forgejo's fork. GitHub's v4 refuses to run against a Forgejo server.

Python 3.9 or later, standard library only.
"""
import difflib
import os
import re
import sys

CI_ON = """\
on:
  pull_request:
  push:
    branches: [main]
"""

CI_ON_FORGEJO = """\
on:
  push:
    branches: [main]
"""

UPDATE_ON = """\
on:
  repository_dispatch:
    types:
      - plugin_release_published
  workflow_dispatch:
    inputs:
      repo:
        description: GitHub repository in owner/name form
        required: true
        type: string
      tag:
        description: Release tag to publish
        required: true
        type: string
"""

UPDATE_ON_FORGEJO = """\
# Forgejo has no repository_dispatch. After the cutover a plugin repository's release job starts this workflow with
# POST /api/v1/repos/bloem-studios/bloem-plugins/actions/workflows/update-catalog.yml/dispatches and
# {"ref": "main", "inputs": {"repo": "<owner>/<name>", "tag": "<tag>"}}, using a bot token that may dispatch here.
# Without repo and tag a run is a dry run: it tests, checks the catalog files against GitHub's and keeps them as an
# artifact, and changes nothing.
on:
  workflow_dispatch:
    inputs:
      repo:
        description: GitHub repository in owner/name form (empty for a dry run)
        required: false
        type: string
      tag:
        description: Release tag to publish (empty for a dry run)
        required: false
        type: string
"""

UPDATE_STEP = """\
      - name: Update catalog manifest
        env:
          GITHUB_TOKEN: ${{ github.token }}
"""

UPDATE_STEP_FORGEJO = """\
      - name: Update catalog manifest
        if: inputs.repo != ''
        env:
          # Not github.token: on Forgejo that is Forgejo's token. The updater reads public GitHub releases without one.
          GITHUB_TOKEN: ''
"""

PUBLISH_STEP = """\
      - name: Commit and push catalog changes
        env:
"""

PUBLISH_STEP_FORGEJO = """\
      - name: Compare the catalog with GitHub's
        env:
          UPDATED: ${{ inputs.repo != '' }}
        run: |
          set -eu
          differ=0
          for file in manifest.json plugins.json; do
            curl -fsSL -o "${RUNNER_TEMP}/github-${file}" \\
              "https://raw.githubusercontent.com/Bloem-Studios/bloem-plugins/${GITHUB_SHA}/${file}"
            if cmp -s "${file}" "${RUNNER_TEMP}/github-${file}"; then
              same="byte-identical to GitHub's"
            else
              same="different from GitHub's"
              differ=1
            fi
            printf '%s: sha256 %s, %s at %s\\n' "${file}" "$(sha256sum < "${file}" | cut -c1-64)" "${same}" "${GITHUB_SHA}"
          done
          if [ "${UPDATED}" != true ] && [ "${differ}" = 1 ]; then
            echo "::error::a dry run changed nothing, so both files must equal GitHub's"
            exit 1
          fi

      - name: Keep the catalog files
        uses: actions/upload-artifact@v4
        with:
          name: catalog
          path: |
            manifest.json
            plugins.json
          if-no-files-found: error

      - name: Commit and push catalog changes
        # Shadow CI: the catalog is published from Forgejo only once it is the primary forge (FORGEJO_PRIMARY, unset
        # until the cutover). The push goes to this repository with the job's own token; the push mirror carries it to
        # GitHub, which stays a public catalog.
        if: vars.FORGEJO_PRIMARY == 'true' && inputs.repo != ''
        env:
"""

PUSH_TOKEN = """\
          BLOEM_CATALOG_PUSH_TOKEN: ${{ secrets.BLOEM_CATALOG_PUSH_TOKEN }}
"""

PUSH_TOKEN_FORGEJO = """\
          BLOEM_CATALOG_PUSH_TOKEN: ${{ github.token }}
"""

BOT = """\
          git config user.name "github-actions[bot]"
          git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
"""

BOT_FORGEJO = """\
          git config user.name "forgejo-actions"
          git config user.email "forgejo-actions@noreply.git.bloem-studios.com"
"""

PUSH = """\
          git pull --rebase https://github.com/Bloem-Studios/bloem-plugins.git main
          git push https://github.com/Bloem-Studios/bloem-plugins.git HEAD:main
"""

PUSH_FORGEJO = """\
          git pull --rebase "${GITHUB_SERVER_URL}/${GITHUB_REPOSITORY}.git" main
          git push "${GITHUB_SERVER_URL}/${GITHUB_REPOSITORY}.git" HEAD:main
"""

WORKFLOWS = {
    'ci.yml': {
        'private_modules': True,
        'replace': [(CI_ON, CI_ON_FORGEJO, 'the pull_request and push triggers')],
    },
    'update-catalog.yml': {
        # The job needs no private module, and without the bot's git credentials the push uses the job's own token.
        'private_modules': False,
        'replace': [
            (UPDATE_ON, UPDATE_ON_FORGEJO, 'the repository_dispatch and workflow_dispatch triggers'),
            (UPDATE_STEP, UPDATE_STEP_FORGEJO, 'the update step and its GITHUB_TOKEN'),
            (PUBLISH_STEP, PUBLISH_STEP_FORGEJO, 'the commit-and-push step'),
            (PUSH_TOKEN, PUSH_TOKEN_FORGEJO, 'BLOEM_CATALOG_PUSH_TOKEN'),
            (BOT, BOT_FORGEJO, 'the commit identity'),
            (PUSH, PUSH_FORGEJO, 'the pull and push URLs'),
        ],
    },
}

# GitHub workflows that get no Forgejo copy, with the reason. Every other GitHub workflow must have one.
NOT_PORTED = {}

GITHUB_DIR = '.github/workflows'
FORGEJO_DIR = '.forgejo/workflows'

# bloem-studios/ci-actions at this commit (GitHub Bloem-Studios/ci-actions, mirrored). Forgejo can't run a private
# action by URL here: the runner clones it with the job's automatic token, which reaches only its own repository
# (403). So the copy checks it out with the CI bot's token and runs it by path.
CI_ACTIONS = 'bloem-studios/ci-actions'
CI_ACTIONS_REF = '37a6fc3a10f430788ba4b71c65e07916a5501af2'
CI_ACTIONS_PATH = '.ci-actions'
CHECKOUT = 'actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4.4.0'
UPLOAD = 'https://code.forgejo.org/forgejo/upload-artifact@16871d9e8cfcf27ff31822cac382bbb5450f1e1e # v4'
SELF_HOSTED = re.compile(r'^(\s*runs-on:) \[self-hosted, linux, x64, bloem-linux, '
                         r'"bloem-run-\$\{\{ github\.run_id \}\}-\$\{\{ github\.run_attempt \}\}", '
                         r'bloem-job-(light|medium|heavy)\]\s*$')


class Drift(Exception):
    """The GitHub workflow no longer has the shape a substitution expects: update this script."""


def indent_of(line):
    return len(line) - len(line.lstrip(' '))


def replace_exact(text, old, new, name, what):
    n = text.count(old)
    if n != 1:
        raise Drift(f'{GITHUB_DIR}/{name}: expected {what} once, found it {n} times')
    return text.replace(old, new)


def runs_on(lines, name):
    """A Bloem self-hosted label set becomes the plain size label of the Forgejo runner."""
    return [SELF_HOSTED.sub(r'\1 bloem-\2', l) for l in lines]


def setup_go(lines, name, private_modules):
    """Each actions/setup-go step becomes a checkout of ci-actions and its go action, with the same inputs."""
    out, i, seen = [], 0, 0
    while i < len(lines):
        m = re.match(r'^(\s*)- uses: actions/setup-go@\S+\s*$', lines[i])
        if not m:
            out.append(lines[i])
            i += 1
            continue
        seen += 1
        ind = m.group(1)
        j, inputs = i + 1, []
        if j < len(lines) and lines[j].strip() == 'with:':
            j += 1
            while j < len(lines) and lines[j].strip() and indent_of(lines[j]) > len(ind) + 2:
                inputs.append(lines[j])
                j += 1
        if j < len(lines) and lines[j].strip() and indent_of(lines[j]) > len(ind):
            raise Drift(f'{GITHUB_DIR}/{name}: a setup-go step with more than uses and with: {lines[j].strip()}')
        if private_modules:
            extra = ['token: ${{ secrets.FORGE_CI_TOKEN }}', 'user: ${{ vars.FORGE_CI_USER }}']
        else:
            extra = ["private-modules: 'false'"]
        out += [
            f'{ind}- name: Check out the shared CI actions',
            f'{ind}  uses: {CHECKOUT}',
            f'{ind}  with:',
            f'{ind}    repository: {CI_ACTIONS}',
            f'{ind}    ref: {CI_ACTIONS_REF}',
            f'{ind}    token: ${{{{ secrets.FORGE_CI_TOKEN }}}}',
            f'{ind}    path: {CI_ACTIONS_PATH}',
            f'{ind}    persist-credentials: false',
            f'{ind}- uses: ./{CI_ACTIONS_PATH}/go',
            f'{ind}  with:',
        ] + inputs + [f'{ind}    {e}' for e in extra]
        i = j
    if not seen:
        raise Drift(f'{GITHUB_DIR}/{name}: no actions/setup-go step')
    return out


def upload_artifact(lines, name):
    return [re.sub(r'uses: actions/upload-artifact@\S+(?: # \S+)?\s*$', 'uses: ' + UPLOAD, l) for l in lines]


def forgejo_copy(name, text):
    spec = WORKFLOWS[name]
    for old, new, what in spec.get('replace', []):
        text = replace_exact(text, old, new, name, what)
    lines = text.splitlines()
    lines = runs_on(lines, name)
    lines = setup_go(lines, name, spec['private_modules'])
    lines = upload_artifact(lines, name)
    while lines and not lines[-1].strip():
        lines.pop()
    for l in lines:
        if 'actions/upload-artifact@' in l or 'actions/download-artifact@' in l or 'self-hosted' in l:
            raise Drift(f'{GITHUB_DIR}/{name}: left unconverted: {l.strip()}')
    header = [f'# Forgejo copy of {GITHUB_DIR}/{name}, generated by scripts/ci/compare-workflows.py --write.',
              '# Edit the GitHub workflow and regenerate; the script lists every difference.']
    return '\n'.join(header + lines) + '\n'


def main(argv):
    write = argv[1:] == ['--write']
    if argv[1:] not in ([], ['--write']):
        print(__doc__.strip())
        return 2
    os.chdir(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
    names = sorted(n for n in os.listdir(GITHUB_DIR) if n.endswith(('.yml', '.yaml')))
    have = sorted(n for n in os.listdir(FORGEJO_DIR) if n.endswith(('.yml', '.yaml'))) if os.path.isdir(FORGEJO_DIR) else []
    bad = 0
    for n in names:
        if n not in WORKFLOWS and n not in NOT_PORTED:
            print(f'{GITHUB_DIR}/{n}: not listed in WORKFLOWS or NOT_PORTED in scripts/ci/compare-workflows.py')
            bad += 1
    for n in have:
        if n not in names:
            print(f'{FORGEJO_DIR}/{n}: no {GITHUB_DIR}/{n} to come from')
            bad += 1
        elif n in NOT_PORTED:
            print(f'{FORGEJO_DIR}/{n}: listed as not ported ({NOT_PORTED[n]})')
            bad += 1
    for n in names:
        if n not in WORKFLOWS:
            continue
        with open(os.path.join(GITHUB_DIR, n), encoding='utf-8') as f:
            try:
                want = forgejo_copy(n, f.read())
            except Drift as e:
                print(f'compare-workflows: {e}')
                bad += 1
                continue
        path = os.path.join(FORGEJO_DIR, n)
        got = open(path, encoding='utf-8').read() if os.path.exists(path) else None
        if got == want:
            continue
        if write:
            os.makedirs(FORGEJO_DIR, exist_ok=True)
            with open(path, 'w', encoding='utf-8') as f:
                f.write(want)
            print(f'wrote {path}')
            continue
        bad += 1
        if got is None:
            print(f'{path} is missing. Run: python3 scripts/ci/compare-workflows.py --write')
        else:
            print(f'{path} differs from what {GITHUB_DIR}/{n} gives. Edit the GitHub workflow, then run --write.')
            sys.stdout.writelines(difflib.unified_diff(want.splitlines(True), got.splitlines(True),
                                                       f'expected/{path}', path))
    if bad:
        return 1
    if not write:
        print(f'{len(WORKFLOWS)} Forgejo workflow copies match {GITHUB_DIR}.')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
