import sys
import sysconfig
from importlib.metadata import distributions
from pathlib import Path

from PyInstaller.utils.hooks import copy_metadata

package = Path(SPECPATH)
root = package.parent
notices = [(str(root / "src/beedazzle/assets/sublime_driver.txt"), "beedazzle/assets"),(str(root / "LICENSE"), "licenses/BeeDazzle"),
           (str(package / "notices" / "*.txt"), "licenses/Tcl-Tk")]
for directory in (Path(sysconfig.get_path("stdlib")), Path(sys.base_prefix)):
    license_file = directory / "LICENSE.txt"
    if license_file.is_file():
        notices.append((str(license_file), "licenses/Python"))
        break
for distribution in distributions():
    for item in distribution.files or ():
        if not item.name.upper().startswith(("LICENSE", "COPYING", "NOTICE")):
            continue
        if ".." in item.parts or not any(p.endswith(".dist-info") for p in item.parts):
            continue
        file = distribution.locate_file(item)
        if file.is_file():
            notices.append((str(file), str(Path("licenses") / item.parent)))

desktop = Analysis([str(package / "desktop.py")], pathex=[str(root / "src")], datas=notices)
agent = Analysis([str(package / "agent.py")], pathex=[str(root / "src")],
                 datas=copy_metadata("mcp") + copy_metadata("mcp-types"))
gui = EXE(PYZ(desktop.pure), desktop.scripts, [], exclude_binaries=True,
          name="BeeDazzle", console=False, upx=False)
stdio = EXE(PYZ(agent.pure), agent.scripts, [], exclude_binaries=True,
            name="beedazzle-mcp", console=True, upx=False)
app = COLLECT(gui, stdio, desktop.binaries, desktop.datas, agent.binaries, agent.datas,
              name="BeeDazzle", upx=False)
