# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['Switch2_Offline_DNS_GUI.pyw'],
    pathex=[],
    binaries=[],
    datas=[('switch2_theme_enhanced.py', '.'), ('switch2_dialogs.py', '.'), ('switch2_helper.py', '.'), ('switch2_lan.py', '.'), ('switch2_lan.ps1', '.'), ('switch2_preflight.py', '.'), ('switch2_adapter.py', '.'), ('switch2_offline_dns_http.py', '.'), ('switch2_dashboard.py', '.')],
    hiddenimports=[],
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
    a.binaries,
    a.datas,
    [],
    name='Switch2_Offline_DNS_GUI',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
