# Atelier Rorona (PC) mesh export
A script to get the mesh data out of the files from Atelier Arland DX trilogy (PC).  The output is in .glb files and .fmt/.ib/.vb/.vgmap that are compatible with DarkStarSword Blender import plugin for 3DMigoto.  Has mostly been tested with Atelier Rorona DX, but has also been lightly tested with Atelier Totori DX and Atelier Meruru DX.  (Atelier Ayesha DX support is planned for later.)

## Credits:
Thank you to ptasev, author of [Ego-PSSG-Editor](https://github.com/ptasev/Ego-PSSG-Editor/), for insights into the structure of the pssg format.  Also, I am as always very thankful for the dedicated reverse engineers at the Kiseki modding discord, for their brilliant work, and for sharing that work so freely.

## Requirements:
1. Python 3.10 and newer is required for use of these scripts.  It is free from the Microsoft Store, for Windows users.  For Linux users, please consult your distro.
2. The numpy module for python is needed.  Install by typing "python3 -m pip install numpy" in the command line / shell.  (The struct, copy, json, math, glob, os, sys, and argparse modules are also required, but these are all already included in most basic python installations.)
3. The output can be imported into Blender as .glb, or as raw buffers using DarkStarSword's amazing plugin: https://github.com/DarkStarSword/3d-fixes/blob/master/blender_3dmigoto.py (tested on commit [5fd206c](https://raw.githubusercontent.com/DarkStarSword/3d-fixes/5fd206c52fb8c510727d1d3e4caeb95dac807fb2/blender_3dmigoto.py))
4. arland_unpack_pssg.py is dependent on lib_fmtibvb.py, which must be in the same folder.
5. [Tales Of Tools](https://github.com/DaZombieKiller/TalesOfTools) is required for extracting and renaming files.

## Usage:
### arland_unpack_pssg.py
Double click the python script and it will search for all model files (.PSSG.gz files) to export them as .glb.  Textures will be placed in a `textures` folder, and meshes will be placed in a `meshes` folder.  All files will be put in a folder with the same name as the .PSSG.gz files.

*Note:* This script can also extract binary files (.g1t texture archives) from .pssg files.

**Command line arguments:**
`arland_unpack_pssg.py [-h] [-t] [-o] shpb_file`

`-t, --textformat`
Output .gltf/.bin format instead of .glb format.

`-h, --help`
Shows help message.

`-o, --overwrite`
Overwrite existing files without prompting.