# PyInstaller spec: one folder with two launchers sharing the same libraries.
#   ATC-ESP32-Flash-Tool.exe   windowed, the app (also runs the per-board workers)
#   atc-flash-tool-cli.exe     console, for terminal use: analyze, package, com-status, selftest ...
# Build:  pyinstaller packaging/atc-flash-tool.spec --noconfirm
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent
ICON = str(ROOT / "src" / "atc_flash_tool" / "assets" / "app.ico")

datas, binaries, hiddenimports = [], [], []
for pkg in ("esptool", "esp_idf_nvs_partition_gen"):
    d, b, h = collect_all(pkg)  # esptool loads its flash stubs and chip classes by name
    datas += d
    binaries += b
    hiddenimports += h
datas += [(str(ROOT / "src" / "atc_flash_tool" / "assets"), "atc_flash_tool/assets")]  # logo and icons
datas += copy_metadata("esptool")  # the About box reads the esptool version from the package metadata
hiddenimports += collect_submodules("serial.tools")
hiddenimports += ["openpyxl.cell._writer"]

# unused Qt parts make the folder much bigger
excludes = ["PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.Qt3DCore", "PySide6.QtQuick",
            "PySide6.QtQml", "PySide6.QtMultimedia", "PySide6.QtCharts", "PySide6.QtDataVisualization",
            "tkinter", "unittest", "pytest"]

a = Analysis(
    [str(ROOT / "packaging" / "gui_entry.py")],
    pathex=[str(ROOT / "src")],
    datas=datas,
    binaries=binaries,
    hiddenimports=hiddenimports,
    excludes=excludes,
)
pyz = PYZ(a.pure)

gui = EXE(pyz, a.scripts, [], exclude_binaries=True, name="ATC-ESP32-Flash-Tool", console=False, icon=ICON)
cli = EXE(pyz, a.scripts, [], exclude_binaries=True, name="atc-flash-tool-cli", console=True, icon=ICON)

coll = COLLECT(gui, cli, a.binaries, a.datas, name="ATC-ESP32-Flash-Tool")
