# PyInstaller recipe for camhub.exe and camtray.exe (on Linux just camhub).  Build from the pc folder:
#     pyinstaller --noconfirm installer/camhub.spec
import os
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

pc = os.path.abspath(".")
datas = [(os.path.join(pc, "camhub", "static"), os.path.join("camhub", "static")),
         # Settings > What's new: one small file per change.
         (os.path.join(pc, "camhub", "releasenotes"), os.path.join("camhub", "releasenotes"))]
if os.path.isdir(os.path.join(pc, "models")):
    datas.append((os.path.join(pc, "models"), "models"))
# Room, door and window sensors: the Zigbee libraries (zigpy keeps its database layouts as .sql files).
zigbee_imports = []
for pkg in ("bellows", "zigpy", "zigpy_znp", "serialx"):
    try:
        zigbee_imports += collect_submodules(pkg)
        datas += collect_data_files(pkg)
    except Exception:
        pass
# Tapo cameras' spotlight, siren and talk (tapo.py): imported only when one is connected.
tapo_imports = collect_submodules("kasa") + ["Crypto.Cipher.AES", "Crypto.Util.Padding"] + [
    m for m in collect_submodules("pytapo") if not m.endswith("webrtc")]      # that one needs more libraries

a = Analysis(
    [os.path.join(pc, "installer", "camhub_entry.py")],
    pathex=[pc],
    datas=datas,
    # ONNX Runtime runs the search model; make sure its DLLs come along.
    binaries=collect_dynamic_libs("onnxruntime"),
    hiddenimports=collect_submodules("uvicorn") + collect_submodules("camhub") + ["onnxruntime"] + zigbee_imports + tapo_imports,
    excludes=["tkinter", "matplotlib", "PyQt5", "PySide6", "IPython", "pytest"],
)
pyz = PYZ(a.pure)
icon = os.path.join(pc, "installer", "homecamera.ico")
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="camhub",
    console=True,
    icon=icon if os.path.exists(icon) else None,
)

# camtray.exe: the system tray icon, run for the signed-in user. A window-less program
# (console=False), so no black window appears at sign-in. Standard library only.
# Linux has no tray icon: the program is opened from the menu.
parts = [exe, a.binaries, a.datas]
if sys.platform == "win32":
    t = Analysis(
        [os.path.join(pc, "installer", "camtray_entry.py")],
        pathex=[pc],
        hiddenimports=["camhub.tray"],
        excludes=["tkinter", "matplotlib", "numpy", "cv2", "fastapi", "uvicorn", "cryptography", "pytest"],
    )
    tray_exe = EXE(
        PYZ(t.pure), t.scripts, [],
        exclude_binaries=True,
        name="camtray",
        console=False,
        icon=icon if os.path.exists(icon) else None,
    )
    parts += [tray_exe, t.binaries, t.datas]
coll = COLLECT(*parts, name="camhub")
