# PyPI Trusted Publishing owner setup

This is a separate manual publication route for verified GitHub release assets.
It does not create Git tags, edit GitHub releases, build a new package, push Docker
images, or run on pushes, PRs, tag creation, or release-note edits.

Before enabling publication, configure the GitHub `pypi` environment to allow
only the `main` branch and require owner approval where supported. Then sign in
to PyPI and establish ownership of `kube-saver`. For an existing owned project,
add a GitHub Trusted Publisher in that project's Publishing settings; for a new
project, create a pending publisher through account Publishing settings. A 404
response does not guarantee name availability.

Use these exact publisher values:

| Field | Value |
|---|---|
| Project name, if pending | `kube-saver` |
| GitHub owner | `pooyanazad` |
| Repository | `kube-saver` |
| Workflow filename | `pypi.yml` |
| Environment | `pypi` |

The owner must complete authentication, account security, ownership, and any
publisher authorization. No long-lived PyPI token belongs in GitHub or chat.

Run **Publish verified package to PyPI** on main first with `publish_pypi=false`.
Use the **new** GitHub release tag, its full source commit and the SHA256 of
the published `SHA256SUMS.txt` file. The original v2.0.0 inputs refer to an
already published release and cannot update its PyPI description.

The workflow requires successful latest main CI for the selected source and
verifies the remote tag, checksum manifest, distribution hashes,
source/metadata versions, Twine 7 checks (required for metadata 2.5), and the
actual installed CLI. It uses the
existing release assets instead of rebuilding them from a later main commit.

After all checks and publisher ownership requirements pass, dispatch again with
`publish_pypi=true` and approve the protected environment job. Only that job has
OIDC `id-token: write`. It rechecks the tag and hashes and refuses an existing
PyPI version; it never skips mismatched files. Network/authentication errors
stop publication. PyPI distribution files cannot be replaced after upload.

## Check the installation instructions on both sites

1. Inspect the built wheel's description before publishing. PyPI renders
   the README packaged with each release. Editing the repository alone does
   not update that description.
2. After publication, verify the project page and downloaded hashes. In a
   fresh virtual environment run `python -m pip install kube-saver` and
   `kube-saver version`. Check the reported version against the intended tag.
3. Pages is independent of PyPI. Review the **Documentation** workflow's
   preview for the merged commit. To deploy an approved build, run that workflow
   on `main` with `publish_docs=true`. Confirm that **Publish approved documentation**
   succeeded and check the [live installation guide](https://pooyanazad.github.io/kube-saver/getting-started/).
   Publishing documentation does not require a new Python release.
