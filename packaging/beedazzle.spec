from pathlib import Path

from PyInstaller.utils.hooks import copy_metadata

package = Path(SPECPATH)
root = package.parent
desktop = Analysis([str(package / "desktop.py")], pathex=[str(root / "src")])
agent = Analysis([str(package / "agent.py")], pathex=[str(root / "src")],
                 datas=copy_metadata("mcp") + copy_metadata("mcp-types"))
gui = EXE(PYZ(desktop.pure), desktop.scripts, [], exclude_binaries=True,
          name="BeeDazzle", console=False, upx=False)
stdio = EXE(PYZ(agent.pure), agent.scripts, [], exclude_binaries=True,
            name="beedazzle-mcp", console=True, upx=False)
app = COLLECT(gui, stdio, desktop.binaries, desktop.datas, agent.binaries, agent.datas,
              name="BeeDazzle", upx=False)
