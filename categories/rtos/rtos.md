# Real-Time Operating System (RTOS)

The real-time operating system schedules the tasks of the firmware: it starts and executes the application tasks according to their timing and priorities and handles their exceptions. The RTOS models differ in their scheduling concept and complexity; the models available for the device families are listed below with their descriptions.

## Using an RTOS in the project

1. Add the RTOS to the project: right-click a folder of the project files tree and select **Add → Real-Time Operating System**, or use **Add to Project...** below.
2. Select the folder in the project files tree to open its configuration: choose the model, the directory of its configuration header and its settings.
3. Register the application tasks in the task list of the configuration (models with a task list): add the task modules of the project, import an existing task configuration or create new task modules. The functions of a task are assigned by name from its module header; functions of other signatures and custom calls are called by generated wrapper functions.
4. **Generate** adds the RTOS files to the folder, generates the configuration header and the task configuration and registers them in the MPLAB project. Save the project to write the changes.

A project contains one RTOS: the RTOS models exclude each other. To change the RTOS, select another model in its folder and generate the code again; the review lists the files of the previous model as removed files.
