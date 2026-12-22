# Verify a merge

```sh
gh api "repos/unixteletype/disk-explorer/commits/$merged/status" --jq '.statuses[] | [.context,.state]'
```

Set `merged` to the [merge SHA](../CONTRIBUTING.md#merge). Check both native workers against that revision. A previous output link survives failed builds.

[Worker operations](https://github.com/unixteletype/nixos/blob/main/docs/native-ci.md) covers logs and retries. To roll back source, revert through a PR. [Viewer delivery](delivery.md) is separate.
