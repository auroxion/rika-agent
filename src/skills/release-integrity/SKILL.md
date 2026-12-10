---
name: release-integrity
description: Prepare and verify a reproducible desktop release. Use when building an AppImage, assembling source archives, updating checksums, or preparing distribution metadata.
license: GPL-3.0-or-later
compatibility: aira-desktop>=0.1
metadata:
  category: release-engineering
---

# Release integrity

1. Start from a clean, tested source tree and record the exact artifact version.
2. Rebuild the distributable with the production script; do not rename or substitute an unverified binary.
3. Run the package verifier, then calculate SHA-256 digests after—not before—the final build.
4. Regenerate corresponding source and build-input archives when shipped code or packaged dependencies change.
5. Validate archive structure, manifest syntax, wheelhouse checksums, and the absence of accidental private files.
6. Publish only measured metadata: file name, size, digest, source URL, and executed verification coverage.

Do not use placeholder checksums, claim a remote release exists before it is uploaded, or submit a package on another person’s behalf.
