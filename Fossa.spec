# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
import tomllib

from PyInstaller.utils.hooks import collect_submodules

with (Path(SPECPATH) / 'pyproject.toml').open('rb') as project_file:
    version = tomllib.load(project_file)['project']['version']

hiddenimports = []
hiddenimports += collect_submodules('gui')
hiddenimports += collect_submodules('db')
hiddenimports += collect_submodules('methods')
hiddenimports += collect_submodules('objects')
hiddenimports += collect_submodules('whoami')


a = Analysis(
    ['gui/fossa.py'],
    pathex=['.', 'gui'],
    binaries=[],
    datas=[('gui/assets', 'gui/assets'), ('gui/themes', 'gui/themes'), ('gui/whoami', 'gui/whoami')],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Fossa',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['gui/assets/icon.icns'],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='Fossa',
)
app = BUNDLE(
    coll,
    name='Fossa.app',
    icon='gui/assets/icon.icns',
    bundle_identifier=None,
    version=version,
    info_plist={'CFBundleVersion': version},
)
