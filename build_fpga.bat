@echo off
rem build_fpga.bat - build the canonical firmware image and a Nexys A7-100T bitstream
cd /d "%~dp0"
python -c "import sys; sys.path.insert(0,'scripts'); import run_regression as r; r.build_fw('zig', r.BUILD/'fpga_fw', 8, 400)"
if not exist build\vivado mkdir build\vivado
pushd build\vivado
call "C:\AMDDesignTools\2026.1\Vivado\bin\vivado.bat" -mode batch -nojournal -log vivado.log -source ..\..\fpga\build.tcl -tclargs ..\fpga_fw\fw.hex ..\fpga_out
popd
