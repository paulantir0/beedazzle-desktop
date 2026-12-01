`labels.dll` is a resource-only Windows test fixture built from `labels.rc`. To regenerate with MinGW binutils on Linux, run these commands in this directory.

```sh
x86_64-w64-mingw32-windres --preprocessor=cpp -i labels.rc -O coff -o labels.obj
x86_64-w64-mingw32-ld --dll --no-insert-timestamp --entry 0 -s -o labels.dll labels.obj
```
