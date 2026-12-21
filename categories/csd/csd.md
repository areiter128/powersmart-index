# Control Stage Designer (CSD)

The Control Stage Designer is used to design the digital control loops of power converters. A control loop model shows the feedback loop as block diagram, from the reference and the compensator to the modulator and the feedback path. The variants of a model are the control loop types it supports, e.g. voltage mode, peak current mode or average current mode control.

## Using the Control Stage Designer in the project

1. Add a control loop to the project: right-click a folder of the project files tree and select **Add → Control Stage Designer**, or use **Add to Project...** below. A new folder is created for the control loop.
2. Select the folder in the project files tree to open the designer: choose the model and the variant of the control loop; the block diagram shows the selected variant.
3. Save the project to write the changes: the model and the variant of each folder are stored in the PowerSmart project settings.

A project can contain any number of control loops, each in its own folder (e.g. a voltage loop and a current loop). The code generation of the control loops is not available yet.
