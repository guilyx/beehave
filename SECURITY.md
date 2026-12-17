# Security policy

## Supported versions

While Beehave is at 0.x, only the latest minor release receives security
fixes. Fixes ship as a new patch release of that minor version.

| Version | Supported |
| --- | --- |
| Latest 0.x minor release | Yes |
| Older releases | No |
| Unreleased `main` | Best effort |

Once 1.0 is out, this table will list the supported release lines explicitly.

## Reporting a vulnerability

**Please do not report security problems in public issues, pull requests or
discussions.**

Report them privately through GitHub's private vulnerability reporting:

1. Open the [Security tab](https://github.com/guilyx/beehave/security) of the
   repository.
2. Click **Report a vulnerability**
   ([direct link](https://github.com/guilyx/beehave/security/advisories/new)).
3. Describe the problem. Helpful details:
   - the Beehave version (`beehave --version`) and Python version;
   - a minimal tree file, config file or command that triggers it;
   - what an attacker can achieve, and under which assumptions;
   - any suggested fix.

Only the maintainer can see the report. If you cannot use GitHub's form,
reach out through the contact options on
[github.com/guilyx](https://github.com/guilyx) and we will find a private
channel.

## What happens next

Beehave is maintained by volunteers, so these are targets, not guarantees:

- We acknowledge the report within **7 days**.
- We confirm whether it is a vulnerability, and how severe, within
  **30 days**, and keep you updated as we work on it.
- We prepare the fix in a private fork, publish a patch release, and then
  publish a GitHub Security Advisory (with a CVE where appropriate).
- We credit you in the advisory unless you prefer to stay anonymous.

Please give us a reasonable chance to release a fix before you disclose the
problem publicly. We aim to do so within 90 days of the report.

## Scope

Beehave reads files that may come from other people: BehaviorTree.CPP XML
(and every file it `<include>`s), `beehave.yaml` and recorded traces. It
writes text, Markdown, Mermaid, DOT, JSON and an HTML page that may be shown
on a terminal, in a pull-request comment or in a browser. In scope, for
example:

- crashes, hangs or excessive memory use caused by a crafted tree or config
  file (Beehave is meant to refuse DTDs and entity tricks outright);
- reading files the user did not ask for;
- output that injects markup or script when a generated Mermaid or DOT
  diagram, Markdown report or HTML page is rendered, or control sequences
  when text output is printed;
- problems in our release pipeline or GitHub Actions workflows.

Out of scope: vulnerabilities in BehaviorTree.CPP itself or in the robots that
run the trees, and issues that require an attacker to already control the
machine running Beehave.

### What a tree file can make Beehave read

An `<include>` is followed wherever it points, as BehaviorTree.CPP does: a
relative path that leaves the folder of the including file
(`../subtrees/dock.xml` is a common layout), an absolute path, a path
through a symbolic link, and a `ros_pkg` path with `..` in it. Beehave does
not confine includes to a folder. Only regular files are opened, each one
once, and nothing is ever written or run. If you analyse a tree from someone
you do not trust (a pull request from a fork), this is what its author can
learn about the machine, through the output and the error message:

- **Whether a path exists and can be read.** A missing file is `included
  file not found`, an unreadable one `cannot read …: Permission denied`, and
  anything else was there and readable.
- **The content of files that are tree files.** A file whose top element is
  `<root>` is read as a tree file wherever it is: its trees are merged into
  the document and show up in the output, and an error in it is reported
  with its line, like an error in any tree.
- **Nothing else about a file outside the folders you pointed at.** When an
  included file is outside the folders of the input files and of the
  packages (`packages:` in the config, `--package`, or a sourced ROS
  workspace for that `ros_pkg`), and it is not XML or its top element is not
  `<root>`, the error is `included file is not a behavior tree file`,
  without the top element, the parser's message or a line number. Inside
  those folders the error says what is wrong and where.

So run Beehave on untrusted trees in a job that holds no secrets and can
read nothing it should not: a container, or a CI job without credentials.

### What ends up in the output

File names in locations are written relative to the current folder when the
file is under it; a file outside it keeps its absolute path, which then
appears in the JSON document, in the HTML page and in messages. Run Beehave
from a folder that holds every file it reads before you publish its output.

Names, labels, port values and messages from a tree, a config or a trace are
data. In text output and in warnings, control characters in them are written
out (`\n`, `\x1b`), so they cannot drive a terminal or start a line of a CI
log. In Mermaid and DOT they only appear inside quoted labels, and in a
one-line comment. In the Markdown reports names are code spans and messages
are escaped, so a tree cannot add a heading, a link, an image, HTML or a
mention to a pull-request comment. In the HTML page they are embedded as
JSON and written as text. JSON output escapes what JSON escapes; C1 control
characters (U+0080 to U+009F) are valid in JSON strings and are written as
they are, so do not print untrusted JSON to a terminal that obeys them.

### Limits

A crafted input is bounded rather than trusted to be small:

| What | Limit | When it is reached |
| --- | --- | --- |
| Nodes of a tree once its subtrees are inlined | 100,000 (`max_nodes`) | `FlattenError` |
| Steps of the search for transitions, over one graph | 1,000,000 (`max_steps`) | the graph is truncated, with a `too-many-paths` warning |
| Guarded transitions out of one action outcome | 1,024 (`max_paths`) | the same warning |
| Elements nested in one XML file | 256 | `ParseError` |
| Checks in a guard that is simplified | 16 (`max_guard_atoms`) | the guard is left as it is, with a note |
| Periodic HELLO and STATE pairs in the frames of a replay | 10,000 | a longer gap gets one pair |
| Deviations a live tracker keeps | 10,000 (`max_deviations`) | the oldest are dropped, and counted |
| Unknown ids a live tracker lists | 1,000 | further ones are counted |

There is no limit on the size of an input file, and the time of `lint` and of
the JSON output grows faster than the size of a very large tree (thousands
of actions, or thousands of checks in a row): give the job a timeout.

## Verifying releases

Every release on PyPI is published from GitHub Actions with trusted
publishing and carries PEP 740 attestations. The files attached to each
GitHub Release are also signed with Sigstore, and the `.sigstore.json`
bundles are next to them.

The signature is made by the `github-release` job of
`.github/workflows/release.yml`, with the identity GitHub gives that
workflow run. A release is normally made by a run that a push to `main`
started (the run creates the version commit and the tag itself, and a tag
pushed by the workflow's own token starts no second run). The identity is
then the workflow **on the `main` branch**, not on the tag, and it is the
same for every release:

```sh
python -m pip install sigstore
python -m sigstore verify github \
  --cert-identity "https://github.com/guilyx/beehave/.github/workflows/release.yml@refs/heads/main" \
  --bundle beehave_bt-X.Y.Z-py3-none-any.whl.sigstore.json \
  beehave_bt-X.Y.Z-py3-none-any.whl
```

Only a release made by pushing a `vX.Y.Z` tag by hand is signed as
`…/release.yml@refs/tags/vX.Y.Z`; no release so far was made that way.

> **Not checked against a published bundle yet.** This recipe is read off
> the workflow file. Earlier versions of this page gave `@refs/tags/vX.Y.Z`
> for every release, which cannot verify a release made from `main`. If the
> command fails, print the identity the bundle was signed with, compare it
> with the workflow, and tell us:

```sh
jq -r '.verificationMaterial | (.certificate // .x509CertificateChain.certificates[0]) | .rawBytes' \
  beehave_bt-X.Y.Z-py3-none-any.whl.sigstore.json \
  | base64 -d | openssl x509 -inform der -noout -ext subjectAltName
```

Because the identity does not name the version, check the version another
way: the file name, and the digest of the file against the one PyPI shows
for that release. The signature tells you the file was built by this
repository's release workflow on `main`; it does not tell you for which tag.
