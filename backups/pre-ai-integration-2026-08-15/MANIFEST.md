# Pre-AI Integration Backup

- Source commit: `3eec01fea41e43e0e1872f1d2bcee15c275a62f8`
- Git tag: `pre-ai-integration-2026-08-15`
- Created: `2026-08-15`

## Files

| File | SHA-256 |
| --- | --- |
| `repository.bundle` | `b071849816cd88a54f59adf9be40844b11af98c77fc3b4d9f0f80923f625f04f` |
| `workspace.tar.gz` | `8c53e3b322908d996e5ab678db2fd6f743bbdd8f38d48c6ae7ecc954c977ca69` |
| `core-mobile-flow.html` | `76040b56aa419bc664437a048d496fcdc9847ad7d02710436ac4e65afbbe945f` |

`repository.bundle` contains all Git refs and history. `workspace.tar.gz`
contains the complete non-Git workspace at backup time, including prior
baselines and design documentation.

No AI API credential is stored in this backup.

## Verify

```bash
shasum -a 256 \
  backups/pre-ai-integration-2026-08-15/repository.bundle \
  backups/pre-ai-integration-2026-08-15/workspace.tar.gz \
  backups/pre-ai-integration-2026-08-15/core-mobile-flow.html
```

## Restore Git Repository

```bash
git clone backups/pre-ai-integration-2026-08-15/repository.bundle restored-repo
```

## Restore Workspace Snapshot

Extract `workspace.tar.gz` into an empty directory.
