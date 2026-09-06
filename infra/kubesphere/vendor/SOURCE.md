# Chart provenance

Upstream: https://github.com/kubesphere/kubesphere
Tag: helm-chart-1.1.5
Chart directory: config/ks-core (including bundled ks-crds and redis-ha dependencies)
Application version: v4.1.3

Source archive: https://codeload.github.com/kubesphere/kubesphere/tar.gz/refs/tags/helm-chart-1.1.5
Source archive SHA256: `9e9d0fcc51777bec62bdf18b995d6f571d1998e0ab5858f9935fca9f65b1b08b`
Packaged chart SHA256: `8a33730010d9f580fba767f12c4150d7ab3b6264d8092d10889109130dd05988`

The chart source was not modified. Packaged with Helm v4.2.3 using:

```text
helm package config/ks-core --destination <project>/infra/kubesphere/vendor
```

The upstream root license is preserved in LICENSE. Local deployment settings
are outside the archive in ../values.yaml.

Helm archives contain timestamps; rebuilding can produce a different archive
hash. SHA256SUMS identifies the exact package included in this repository.
