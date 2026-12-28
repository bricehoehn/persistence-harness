# Parts made by others in Persistence Harness

Persistence Harness itself is free and open source under the Apache License,
version 2.0 (LICENSE). Copyright 2026 Brice Hoehn.
The parts below belong to their makers and come under their own licences, not
under that one. The full licence texts are in the folder `app/docs/licences`.

## Inside the installer

| Part | Version | Licence | Full text |
|---|---|---|---|
| Python (embeddable package, from python.org) | 3.14.11 | PSF Licence; includes Microsoft code | app/docs/licences/python.txt |
| Software built into Python (OpenSSL, expat, zlib, libffi, libmpdec and others) | with 3.14.11 | several | app/docs/licences/python-incorporated.txt, app/docs/licences/python.txt |
| Microsoft Edge WebView2 SDK | 1.0.4402.50 | Microsoft, BSD style | app/docs/licences/other-components.txt |
| Inno Setup (installer and uninstaller) | 7.1.1 | Inno Setup Licence | app/docs/licences/other-components.txt |
| Chat templates derived from Qwen's, changed | - | Apache-2.0, Copyright 2026 Alibaba Cloud | app/docs/licences/other-components.txt |

Python also has SQLite (public domain) and liblzma from XZ Utils (0BSD, earlier
parts public domain) built in. Neither asks for a notice; they are named to make
the list whole.

## Python packages

Texts: app/docs/licences/python-packages.txt. ONNX Runtime's own list of further parts:
app/docs/licences/onnxruntime-third-party.txt. Rust libraries built into
tokenizers and py_rust_stemmers: app/docs/licences/rust-crates.txt.

| Package | Version | Licence |
|---|---|---|
| anyio | 4.16.0 | MIT |
| certifi | 2026.11.20 | MPL-2.0 |
| cffi | 2.1.1 | MIT-0 |
| charset-normalizer | 3.5.3 | MIT |
| click | 8.5.1 | BSD-3-Clause |
| colorama | 0.4.6 | BSD-3-Clause |
| fastembed | 0.9.1 | Apache-2.0 |
| filelock | 4.5.1 | MIT |
| fsspec | 2026.9.0 | BSD-3-Clause |
| h11 | 0.16.0 | MIT |
| httpcore | 1.0.9 | BSD-3-Clause |
| httpx | 0.29.0 | BSD-3-Clause |
| huggingface_hub | 1.33.0 | Apache-2.0 |
| idna | 3.22 | BSD-3-Clause |
| Jinja2 | 3.1.6 | BSD-3-Clause |
| loguru | 0.7.3 | MIT |
| MarkupSafe | 3.0.4 | BSD-3-Clause |
| mmh3 | 5.3.2 | MIT |
| numpy | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| onnxruntime | 1.32.0 | MIT |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause |
| pillow | 13.0.0 | MIT-CMU |
| py_rust_stemmers | 0.1.8 | MIT |
| pycparser | 3.12 | BSD-3-Clause |
| PyNaCl | 1.6.2 | Apache-2.0; includes libsodium, ISC |
| PyYAML | 6.0.4 | MIT |
| requests | 2.34.2 | Apache-2.0 |
| tokenizers | 0.23.3 | Apache-2.0 |
| tqdm | 4.70.1 | MPL-2.0 AND MIT |
| typing_extensions | 4.16.0 | PSF-2.0 |
| tzdata | 2026.6 | Apache-2.0 |
| urllib3 | 2.8.0 | MIT |
| win32_setctime | 1.2.1 | MIT |

NumPy includes OpenBLAS and Microsoft's C++ library. Pillow includes brotli,
FreeType, HarfBuzz, lcms2, libavif, libjpeg-turbo, libpng, libwebp, OpenJPEG,
libtiff, xz, zlib-ng, raqm and pybind11.

Portions of this software are copyright (c) The FreeType Project
(www.freetype.org). All rights reserved.
This software is based in part on the work of the Independent JPEG Group.

### Source code of the parts under the Mozilla Public License 2.0

- certifi 2026.11.20: https://pypi.org/project/certifi/2026.11.20/#files
- tqdm 4.70.1: https://pypi.org/project/tqdm/4.70.1/#files

## Downloaded by setup from their makers

These are not inside our installer. You get them from their makers, under their
terms. Setup shows each with its source and licence before anything is loaded.

| Part | Version | Licence |
|---|---|---|
| llama.cpp (model engine), ggml-org | b13710 for CUDA 13.5, else b13171 | MIT: https://github.com/ggml-org/llama.cpp/blob/b13710/LICENSE |
| Strata (model engine), Niko1221, with NVIDIA's CUDA runtime files and Python 3.12 inside | 0.2.38 (engine 0.1.89-0.1.90) | MIT: https://github.com/Niko1221/Strata/blob/v0.2.38/LICENSE, NVIDIA: https://docs.nvidia.com/cuda/eula/index.html |
| Qwen4-35B-A3B model for Strata, packed by Strata | revision 7075570a | Apache-2.0 |
| NVIDIA CUDA runtime files, only for NVIDIA cards | 13.5 or 12.4 | NVIDIA: https://docs.nvidia.com/cuda/eula/index.html |
| Qwen4-35B-A3B model and vision file, packed by Unsloth | revision 3260a77d | Apache-2.0 |
| mxbai-embed-large-v1 (memory search), Mixedbread | revision b33106f5 | Apache-2.0 |
| QEMU, Windows build by Stefan Weil | 11.1.0 (20260811) | GPL-2.0: https://www.qemu.org/license.html |
| 7-Zip, only to unpack QEMU | 26.06 | LGPL with unRAR limit: https://www.7-zip.org/license.txt |
| Debian, with XFCE, Firefox ESR and other programs | 13.8.0 | various free licences: https://www.debian.org/legal/licenses/ |
| Microsoft Visual C++ runtime, only if missing | newest 14.x | Microsoft: https://visualstudio.microsoft.com/license-terms/vs2022-cruntime/ |

Only if you add a speech model for dictation:

| Part | Version | Licence |
|---|---|---|
| transcribe.cpp (speech program), handy-computer | 0.6.0 | MIT: https://github.com/handy-computer/transcribe.cpp/blob/v0.6.0/LICENSE |
| Cohere Transcribe 2.0, converted by handy-computer | revision c5ee570b | Apache-2.0 |
| Cohere Transcribe 2.0 Nano, converted by handy-computer | revision e964315c | Apache-2.0 |
| Whisper large-v3-turbo, OpenAI, converted by handy-computer | revision 18ada752 | MIT |

## You may also need

Windows features (Windows Hypervisor Platform, OpenSSH Client) and your graphics
driver are part of your PC. Tailscale, for remote access, you install yourself:
https://tailscale.com/terms

## Content and names

Text from Wikipedia is under CC BY-SA 4.0. Names of products are trade marks of
their owners. Persistence Harness is not connected with or supported by any of
them.
