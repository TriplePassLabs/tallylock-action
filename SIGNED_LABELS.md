# Signed labels (`sign: true`)

`attach` can sign the receipt file with the release job's own workflow identity and attach the signed label as a third asset, `tallylock-<name>-<plan8>.tallylock.label.sigstore.json`. A signed label is a Sigstore bundle: a keyless signature over the receipt file's exact bytes, with the statement "tested by the builder", recorded in Sigstore's public transparency log. See [Sign a receipt](https://github.com/TriplePassLabs/tallylock#sign-a-receipt).

The release job of [the release workflow](docs/RELEASES.md#the-workflow) becomes:

```yaml
  release:
    needs: [check, store]
    if: ${{ needs.check.outputs.verdict == 'pass' }}
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    environment: release
    permissions:
      contents: write
      id-token: write
    steps:
      - name: Create the release with the receipt and a signed label attached
        uses: TriplePassLabs/tallylock-action/attach@278f0da18b11f25fab6db7cec4fc3ed7b9d242b6 # v2.1.7
        with:
          store-tip: ${{ needs.store.outputs.tip }}
          sign: 'true'
```

What `sign: 'true'` does, after the re-gate passed and before the draft exists:

1. It runs only on a tag push of the tag being released (`sign_needs_tag_push`, exit 2 otherwise).
2. In a private or internal repository it stops with exit 2 (`sign_private_repository`) unless `sign-private-repository: 'true'`: signing writes the repository's name, the workflow path, the tag and the commit to a public log, where they stay forever.
3. It installs TallyLock with the signing extra from `requirements/sign/tallylock-<version>.txt`, hash-pinned like the base install. A version with no signing file is exit 2 (`sign_not_shipped`).
4. It peels the tag through the GitHub API, up to four tag objects deep, and requires the commit to be the candidate plan's commit (exit 3 otherwise).
5. It runs `tallylock label sign` with the job's OIDC token and the tag statement, then the reader's own check, `tallylock label verify ... --github OWNER/REPO --repository-id N --allow-declared-tag --tuf`. Both must pass, with the commit binding `matched` or `tag_declared`, or the job stops with exit 5. It allows a declared tag because step 4 has just peeled the tag through the GitHub API itself. If the API cannot be read the job stops with exit 5; if the tag peels to another commit, or to something that is not a commit, it stops with exit 3.
6. It uploads the receipt file, the gate report and the label, never with `--clobber`, and runs `gh release verify-asset` on all three when the release is immutable.

Any signing failure (Sigstore unreachable, no token, a failed check) fails the release job before the draft is created. Nothing is published, and a re-run of the release job retries. The release is never published without its label: an immutable release cannot take one afterwards. Without `permissions: id-token: write` the job stops with `no_identity_token`.

Only the release job needs `id-token: write`. The check job, which runs your eval, must never have it; the action also removes the token request variables from the eval's environment. The gate never reads a label, and the baseline finder never takes a label for a receipt.

The certificate names `https://github.com/OWNER/REPO/.github/workflows/<file>@refs/tags/<tag>` under the issuer `https://token.actions.githubusercontent.com`. A reader checks the label with:

```sh
pipx install 'tallylock[sign]'
tallylock label verify tallylock-release-3f2a9c1d.tallylock.json tallylock-release-3f2a9c1d.tallylock.label.sigstore.json --github OWNER/REPO
```

The job summary prints this command with the real names, the signer, the Rekor log entry and the commit binding. When the binding is `tag_declared` it adds `--allow-declared-tag`, which a reader needs for such a label because only the signer states where the tag points. If the TallyLock version the action installs has an older Sigstore trust root than the one used to sign, the summary also says which TallyLock version, or `--tuf`, a reader needs.

A team that signs from a reusable workflow in another repository signs as that workflow; `--github` refuses it, and readers use `--identity` with that workflow's exact identity.

## Checking a label with GitHub's tools

The label has the same format as a GitHub artifact attestation: a Sigstore bundle with an in-toto statement over the receipt file's digest. `gh` checks it directly:

```sh
gh attestation verify tallylock-release-3f2a9c1d.tallylock.json --bundle tallylock-release-3f2a9c1d.tallylock.label.sigstore.json \
  --repo OWNER/REPO --predicate-type https://triplepasslabs.com/tallylock/label/v1
```

`attach` does not store the label in GitHub's attestation store. A public repository can add it by hand, so that `gh attestation verify` finds it without `--bundle`, with the REST endpoint that `actions/attest` uses, from a job with `permissions: attestations: write`:

```sh
jq -n --slurpfile bundle LABEL '{bundle: $bundle[0]}' | gh api -X POST repos/OWNER/REPO/attestations --input -
```

In a private repository, GitHub's own attestations are signed by GitHub's Sigstore instance, which has no public log and a different trust root; a label from `attach` is always signed on Sigstore's public instance.
