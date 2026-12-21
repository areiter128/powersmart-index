# Target Device Abstraction Layer (TDAL)

The Target Device Abstraction Layer provides silicon-independent access to the peripherals of the target device. Its header files map the special function registers (SFRs) of the peripherals onto common data types and access functions, so that drivers and application code use the same interface on all devices of a family. The layer adapts itself to the selected target device by conditional compilation.

The TDAL is the foundation of the other PowerSmart components: the RTOS and the drivers include `xc_tdal.h`.

## Using the TDAL in the project

1. Add the TDAL to the project: right-click a folder of the project files tree and select **Add → Target Device Abstraction Layer**, or use **Add to Project...** below.
2. Select the folder in the project files tree to open its configuration: choose the model matching the device of the project.
3. **Generate** adds the TDAL files to the folder, registers them in the MPLAB project and adds the folder to the include directories. Save the project to write the changes.

A project contains one TDAL.
