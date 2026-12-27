# -*- mode: python ; coding: utf-8 -*-
"""Spec compartilhado do PyInstaller para Windows 11 e macOS ARM64.

Variáveis de ambiente (definidas pelos scripts packaging/windows/build.ps1 e
packaging/macos/build.sh):
  LIVEVIEW_BUNDLE_LIBMPV  caminho da libmpv (libmpv-2.dll / libmpv.2.dylib)
  LIVEVIEW_BUNDLE_DENO    caminho do executável Deno (usado pelo yt-dlp)
  LIVEVIEW_ICON           caminho do ícone (.ico no Windows / .icns no macOS)
  LIVEVIEW_VERSION_FILE   (Windows, opcional) arquivo de versão do PyInstaller
"""

import os
import re
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).resolve().parent.parent
VERSION = (ROOT / "liveview" / "__init__.py").read_text(encoding="utf-8").split('__version__ = "')[1].split('"')[0]

datas = []
binaries = []
# Importados sob demanda (from . import ...) — garantir no pacote congelado.
hiddenimports = ["liveview.win_appbound", "liveview.safari_cookies"]

for pkg in ("yt_dlp", "yt_dlp_ejs", "websockets"):
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception:
        pass

# Interface nova (liveview --nova-interface): módulos importados sob demanda + a página HTML.
NOVA = ROOT / "liveview" / "nova"
if not (NOVA / "pagina" / "index.html").is_file():
    raise SystemExit(f"ERRO: página da interface nova não encontrada em {NOVA / 'pagina'}")
hiddenimports += ["liveview.nova"] + [
    f"liveview.nova.{p.stem}" for p in sorted(NOVA.glob("*.py")) if p.stem not in ("__init__", "__main__")
]
hiddenimports += ["PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebChannel"]
datas.append((str(NOVA / "pagina"), "liveview/nova/pagina"))

libmpv = os.environ.get("LIVEVIEW_BUNDLE_LIBMPV", "").strip()
if libmpv and os.path.isfile(libmpv):
    binaries.append((libmpv, "."))

deno = os.environ.get("LIVEVIEW_BUNDLE_DENO", "").strip()
if deno and os.path.isfile(deno):
    binaries.append((deno, "."))

# arquivos de apoio da UI (ícone/metainfo/licença)
for rel in ("LICENSE", "packaging/liveview.metainfo.xml", "packaging/icons/liveview.svg"):
    p = ROOT / rel
    if p.is_file():
        datas.append((str(p), "liveview-data"))

icon = os.environ.get("LIVEVIEW_ICON", "").strip()
if not icon:
    default_icon = ROOT / "packaging" / "icons" / ("liveview.ico" if sys.platform == "win32" else "liveview.icns")
    if default_icon.is_file():
        icon = str(default_icon)

version_file = os.environ.get("LIVEVIEW_VERSION_FILE", "").strip()
if sys.platform != "win32":
    version_file = ""

# QtWebEngineCore/Widgets, QtWebChannel, QtNetwork e QtPrintSupport ficam (interface nova). Os
# módulos Python de Quick/Qml/Positioning/OpenGL saem; as bibliotecas do Qt com esses nomes entram
# sozinhas, porque o WebEngine depende delas (o PyInstaller segue as dependências dos binários).
excludes = [
    "PySide6.QtWebEngineQuick",
    "PySide6.QtQuick", "PySide6.QtQml", "PySide6.QtQuickWidgets", "PySide6.QtQuick3D",
    "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets", "PySide6.QtCharts",
    "PySide6.QtDataVisualization", "PySide6.QtGraphs", "PySide6.Qt3DCore",
    "PySide6.Qt3DRender", "PySide6.Qt3DInput", "PySide6.Qt3DLogic", "PySide6.Qt3DExtras",
    "PySide6.QtDesigner", "PySide6.QtUiTools", "PySide6.QtHelp", "PySide6.QtSql",
    "PySide6.QtTest", "PySide6.QtBluetooth", "PySide6.QtNfc", "PySide6.QtPositioning",
    "PySide6.QtLocation", "PySide6.QtSensors", "PySide6.QtSerialPort", "PySide6.QtSerialBus",
    "PySide6.QtWebSockets", "PySide6.QtRemoteObjects",
    "PySide6.QtScxml", "PySide6.QtStateMachine", "PySide6.QtTextToSpeech", "PySide6.QtPdf",
    "PySide6.QtPdfWidgets", "PySide6.QtNetworkAuth", "PySide6.QtHttpServer",
    "PySide6.QtSpatialAudio", "PySide6.QtConcurrent", "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets", "PySide6.QtXml",
    "tkinter", "unittest", "pytest", "pydoc_data",
]

a = Analysis(
    [str(ROOT / "packaging" / "pyinstaller" / "entrypoint.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=1,
)


def _dispensavel(destino: str) -> bool:
    """Arquivos do WebEngine/Qt que o app não usa: idiomas além de pt-BR/en-US, DevTools e QML."""
    nome = destino.replace("\\", "/")
    base = nome.rsplit("/", 1)[-1]
    if "/qtwebengine_locales/" in nome:
        return base not in ("pt-BR.pak", "en-US.pak")
    if base.startswith("qtwebengine_devtools_resources") or re.search(r"\.debug\.(pak|bin)$", base):
        return True
    return re.search(r"(^|/)PySide6/(Qt/)?qml/", nome) is not None


a.datas = [t for t in a.datas if not _dispensavel(t[0])]
a.binaries = [t for t in a.binaries if not _dispensavel(t[0])]

pyz = PYZ(a.pure)

exe_kwargs = dict(
    name="LiveView",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=True,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
if icon:
    exe_kwargs["icon"] = icon
if version_file and os.path.isfile(version_file):
    exe_kwargs["version"] = version_file

exe = EXE(pyz, a.scripts, [], exclude_binaries=True, **exe_kwargs)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="LiveView",
)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="LiveView.app",
        icon=icon or None,
        bundle_identifier="com.marcio2aa.liveview",
        version=VERSION,
        info_plist={
            "CFBundleName": "LiveView",
            "CFBundleDisplayName": "LiveView",
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "11.0",
            "NSPrincipalClass": "NSApplication",
            "NSRequiresAquaSystemAppearance": False,
            "LSApplicationCategoryType": "public.app-category.video",
        },
    )
