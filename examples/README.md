# Wuji SDK Examples

This package contains C and Python examples, build files, and example data for Wuji SDK.

## Get Started

Download `wuji-sdk-examples-<VERSION>.zip` from [Wuji SDK Releases](https://github.com/wuji-technology/wuji-sdk/releases). `VERSION` is the version in the ZIP filename and the release tag `v<VERSION>`, without the leading `v`. For example, `wuji-sdk-examples-2026.11.9.zip` corresponds to release `v2026.11.9`.

Extract the ZIP and enter its root directory. Replace `VERSION` with the version from the downloaded filename:

```bash
unzip wuji-sdk-examples-VERSION.zip
cd wuji-sdk-examples-VERSION
```

The extracted directory contains `LICENSE` and `examples/`. The examples do not include the SDK. Use the same `VERSION` when getting the SDK:

- [C examples](c/README.md): download the C SDK archive for your platform from the same release.
- [Python examples](python/README.md): install `wuji-sdk` at the same version from PyPI and install the extra dependencies listed in the instructions.

The package is distributed under the [MIT license](../LICENSE).
