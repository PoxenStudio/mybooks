# MyReader fallback patches (AGPL-3.0)

`patches/0001-static-export-and-embed.patch` is a temporary fallback for
MyReader releases that do not yet include the static-export feature from
MyReader PR #62:

- https://github.com/PoxenStudio/MyReader/pull/62

The desktop build prefers MyReader's own `build-web-static` script. These
patches are applied only when the selected MyReader checkout lacks that
script; they are reverted after the build. Once PR #62 is merged and a
MyReader release containing it is available, delete this directory and let
the build use upstream directly.

These patches are derivative works of MyReader source and are therefore
licensed under **AGPL-3.0** (see `LICENSE-AGPL-3.0.txt`), not the BSD-2
license of the surrounding MyBooks repository. They are build-time patches
for a separate MyReader static artifact and are not linked into the MyBooks
server code.
