"""Keep physical trigger input fresh and route DualSense feedback to its device."""


def apply(java, modify):
    modify("binding/input/ControllerHandler.java", [
        ("private final SparseArray<InputDeviceContext> inputDeviceContexts = new SparseArray<>();",
         """private final SparseArray<InputDeviceContext> inputDeviceContexts = new SparseArray<>();
    public cn.home.streamgateway.StreamTriggers homeTriggers;"""),
        ("context.assignedControllerNumber = true;", """context.assignedControllerNumber = true;
        if (homeTriggers != null && isDualSense(context)) {
            homeTriggers.bind(context.controllerNumber, context.id);
        }"""),
        ("public void onInputDeviceRemoved(int deviceId) {", """public void onInputDeviceRemoved(int deviceId) {
        if (homeTriggers != null) homeTriggers.removed(deviceId);"""),
    ])
    modify("Game.java", [
        ("private GameControls controls;", """private GameControls controls;
    private final cn.home.streamgateway.StreamTriggers homeTriggers =
            new cn.home.streamgateway.StreamTriggers();"""),
        ("controllerHandler = new ControllerHandler(this, conn, this, prefConfig);",
         """controllerHandler = new ControllerHandler(this, conn, this, prefConfig);
        homeTriggers.configure(this);
        controllerHandler.homeTriggers = homeTriggers;"""),
        ("public void quit() { requestGameExit(); }", """public void quit() { requestGameExit(); }
            public String triggerStatus() { return homeTriggers.status(); }
            public boolean triggersOn() { return homeTriggers.enabled(); }
            public boolean canToggleTriggers() { return homeTriggers.canToggle(); }
            public void toggleTriggers() { if (controlsActive()) homeTriggers.toggle(); }"""),
        ("                attachControls();", """                controllerHandler.onInputReady();
                attachControls();
                homeTriggers.visible(controlsActive());"""),
        ("homeForeground = true;", """homeForeground = true;
        homeTriggers.visible(controlsActive());"""),
        ("isHidingOverlays = true;", """isHidingOverlays = true;
                homeTriggers.visible(false);"""),
        ("isHidingOverlays = false;", """isHidingOverlays = false;
                homeTriggers.visible(controlsActive());"""),
        ("protected void onPause() {", """protected void onPause() {
        homeTriggers.visible(false);"""),
        ("public void onUserLeaveHint() {", """public void onUserLeaveHint() {
        homeTriggers.visible(false);"""),
        ("public void connectionTerminated(final int errorCode) {",
         """public void connectionTerminated(final int errorCode) {
        homeTriggers.end();"""),
        ("private void stopConnection() {", """private void stopConnection() {
        homeTriggers.end();"""),
        ("protected void onDestroy() {", """protected void onDestroy() {
        homeTriggers.end();"""),
    ])
    apply_trigger_refresh(modify)
    apply_profiles(modify)
    apply_battery(modify)


def apply_battery(modify):
    """Reuse the controller worker's single battery sample, never poll from the UI."""
    modify("Game.java", [
        ("controls.hideForPip(isHidingOverlays);", """controls.hideForPip(isHidingOverlays);
        homeTriggers.onBattery(controls::setBattery);"""),
        ("private void detachControls() {", """private void detachControls() {
        homeTriggers.onBattery(null);"""),
    ])
    modify("binding/input/ControllerHandler.java", [
        ("import com.limelight.TriggerRefresh;", """import com.limelight.TriggerRefresh;
import com.limelight.PadBattery;"""),
        ("// This must not be called on the main thread due to risk of ANRs!\n    @SuppressLint(\"InlinedApi\")\n    private void sendControllerBatteryPacket(InputDeviceContext context) {",
         """private void reportPadBattery(InputDeviceContext pad, PadBattery reading) {
        if (!isDualSense(pad) || pad.batteryStopped) return;
        mainThreadHandler.post(() -> {
            // Ignore samples from before a disconnect, device migration or ID reuse.
            if (!stopped && !pad.batteryStopped && inputDeviceContexts.get(pad.id) == pad && homeTriggers != null) {
                homeTriggers.reportBattery(pad.id, pad.controllerNumber, reading);
            }
        });
    }

    // This must not be called on the main thread due to risk of ANRs!
    @SuppressLint("InlinedApi")
    private void sendControllerBatteryPacket(InputDeviceContext context) {"""),
        ("""if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S && context.inputDevice.getBatteryState().isPresent()) {
            currentBatteryStatus = context.inputDevice.getBatteryState().getStatus();
            currentBatteryCapacity = context.inputDevice.getBatteryState().getCapacity();
        }""",
         """BatteryState sample = Build.VERSION.SDK_INT >= Build.VERSION_CODES.S
                ? context.inputDevice.getBatteryState() : null;
        if (sample != null && sample.isPresent()) {
            currentBatteryStatus = sample.getStatus();
            currentBatteryCapacity = sample.getCapacity();
        }"""),
        ("""else {
            return;
        }

        if (currentBatteryStatus != context.lastReportedBatteryStatus ||""",
         """else {
            reportPadBattery(context, PadBattery.UNKNOWN);
            return;
        }

        if (isDualSense(context)) {
            reportPadBattery(context, PadBattery.from(currentBatteryCapacity,
                    currentBatteryStatus == BatteryState.STATUS_CHARGING));
        }
        if (currentBatteryStatus != context.lastReportedBatteryStatus ||"""),
        ("public final Runnable batteryStateUpdateRunnable = new Runnable() {",
         """private volatile boolean batteryStopped;
        public final Runnable batteryStateUpdateRunnable = new Runnable() {"""),
        ("""sendControllerBatteryPacket(InputDeviceContext.this);

                // Requeue the callback
                backgroundThreadHandler.postDelayed(this, BATTERY_RECHECK_INTERVAL_MS);""",
         """if (batteryStopped) return;
                try {
                    sendControllerBatteryPacket(InputDeviceContext.this);
                } catch (RuntimeException e) {
                    // An OEM battery provider may disappear while the device is removed.
                    reportPadBattery(InputDeviceContext.this, PadBattery.UNKNOWN);
                }
                if (!batteryStopped) backgroundThreadHandler.postDelayed(this,
                        isDualSense(InputDeviceContext.this) ? 30000 : BATTERY_RECHECK_INTERVAL_MS);"""),
        ("backgroundThreadHandler.removeCallbacks(batteryStateUpdateRunnable);",
         """batteryStopped = true;
            backgroundThreadHandler.removeCallbacks(batteryStateUpdateRunnable);"""),
    ])


def apply_trigger_refresh(modify):
    handler = "binding/input/ControllerHandler.java"
    modify(handler, [
        ("package com.limelight.binding.input;", """package com.limelight.binding.input;

import com.limelight.TriggerRefresh;"""),
        ("private final Handler mainThreadHandler;", """private final Handler mainThreadHandler;
    private final TriggerRefresh triggerRefresh;"""),
        ("this.mainThreadHandler = new Handler(Looper.getMainLooper());",
         """this.mainThreadHandler = new Handler(Looper.getMainLooper());
        this.triggerRefresh = new TriggerRefresh(new TriggerRefresh.Clock() {
            public long now() { return android.os.SystemClock.uptimeMillis(); }
            public void post(Runnable task, long ms) { mainThreadHandler.postDelayed(task, ms); }
            public void remove(Runnable task) { mainThreadHandler.removeCallbacks(task); }
        }, conn::sendControllerInput);"""),
        ("newContext.migrateContext(existingContext);",
         """if (existingContext.assignedControllerNumber) {
            triggerRefresh.clear(existingContext.controllerNumber);
        }
        newContext.migrateContext(existingContext);"""),
        ("public void stop() {", """public void setTriggerRefreshVisible(boolean active) {
        triggerRefresh.visible(active);
        // Key-up events can be lost while the activity is out of focus.
        if (!active) {
            for (int i = 0; i < inputDeviceContexts.size(); i++) {
                GenericControllerContext device = inputDeviceContexts.valueAt(i);
                device.leftTrigger = device.rightTrigger = 0;
            }
            for (int i = 0; i < usbDeviceContexts.size(); i++) {
                GenericControllerContext device = usbDeviceContexts.valueAt(i);
                device.leftTrigger = device.rightTrigger = 0;
            }
        }
    }

    public void stop() {"""),
        ("stopped = true;", """stopped = true;
        triggerRefresh.stop();"""),
        ("""conn.sendControllerInput(context.controllerNumber, getActiveControllerMask(),
                    (short) 0,
                    (byte) 0, (byte) 0,
                    (short) 0, (short) 0,
                    (short) 0, (short) 0);""",
         """triggerRefresh.send(context.controllerNumber, getActiveControllerMask(),
                    0, (byte)0, (byte)0, (short)0, (short)0, (short)0, (short)0, false);"""),
        ("private void sendControllerInputPacket(GenericControllerContext originalContext) {",
         """private boolean isDualSense(GenericControllerContext context) {
        return context instanceof InputDeviceContext
                && ((InputDeviceContext) context).hasJoystickAxes && context.vendorId == 0x054c
                && (context.productId == 0x0ce6 || context.productId == 0x0df2);
    }

    private void sendControllerInputPacket(GenericControllerContext originalContext) {
        boolean physicalHeld = false;
        if (originalContext != defaultContext && !triggerRefresh.isVisible()) {
            originalContext.leftTrigger = originalContext.rightTrigger = 0;
        }"""),
        ("""conn.sendControllerInput(controllerNumber, getActiveControllerMask(),
                    (short)0, (byte)0, (byte)0, (short)0, (short)0, (short)0, (short)0);""",
         """triggerRefresh.send(controllerNumber, getActiveControllerMask(),
                    0, (byte)0, (byte)0, (short)0, (short)0, (short)0, (short)0, false);"""),
        ("""conn.sendControllerInput(controllerNumber, getActiveControllerMask(),
                    inputMap,
                    leftTrigger, rightTrigger,
                    leftStickX, leftStickY,
                    rightStickX, rightStickY);""",
         """triggerRefresh.send(controllerNumber, getActiveControllerMask(),
                    inputMap, leftTrigger, rightTrigger,
                    leftStickX, leftStickY, rightStickX, rightStickY, physicalHeld);"""),
    ])
    # Only physical, non-DualSense pads should arm the timer. The existing
    # DualSense feedback and on-screen controller paths keep their own cadence.
    modify(handler, [
        ("inputMap |= context.inputMap;", """inputMap |= context.inputMap;
                if ((context.leftTrigger != 0 || context.rightTrigger != 0) && !isDualSense(context)) {
                    physicalHeld = true;
                }"""),
    ], expected_count=2)
    # A digital-only pad may advertise unused axes. Until an axis actually
    # moves, let its key-up (not a stick report containing zeros) release it.
    for side, axis in (("leftTrigger", "lt"), ("rightTrigger", "rt")):
        modify(handler, [
            (f"context.{side} = (byte)({axis} * 0xFF);",
             f"if (context.{side}AxisUsed) context.{side} = TriggerRefresh.axis({axis});"),
            (f"context.{side} = (byte)({side} * 0xFF);",
             f"context.{side} = TriggerRefresh.axis({side});"),
        ])
        for source, count in (("context", 2), ("defaultContext", 1)):
            modify(handler, [
                (f"{side} |= maxByMagnitude({side}, {source}.{side});",
                 f"{side} = TriggerRefresh.peak({side}, {source}.{side});")
            ], expected_count=count)

    modify("Game.java", [
        ("super.onWindowFocusChanged(hasFocus);", """super.onWindowFocusChanged(hasFocus);
        if (controllerHandler != null) controllerHandler.setTriggerRefreshVisible(hasFocus && controlsActive());"""),
    ])
    modify("Game.java", [
        ("homeTriggers.visible(controlsActive());", """homeTriggers.visible(controlsActive());
        if (controllerHandler != null) controllerHandler.setTriggerRefreshVisible(controlsActive() && hasWindowFocus());"""),
        ("homeTriggers.visible(false);", """homeTriggers.visible(false);
        if (controllerHandler != null) controllerHandler.setTriggerRefreshVisible(false);"""),
    ], expected_count=3)


def apply_profiles(modify):
    # The host selects a virtual device on the first packet per slot. Wait for
    # native input initialization, then announce connected pads before any OSC
    # state. A secondary touchpad/keyboard must not replace its main gamepad.
    modify("binding/input/ControllerHandler.java", [
        ("private boolean stopped = false;", """private boolean stopped = false;
    private boolean inputReady;

    public synchronized void onInputReady() {
        if (stopped || inputReady) return;
        for (int id : inputManager.getInputDeviceIds()) {
            InputDevice pad = inputManager.getInputDevice(id);
            if (pad == null || pad.isVirtual() || !hasJoystickAxes(pad)) continue;
            InputDeviceContext device = inputDeviceContexts.get(id);
            if (device == null) {
                device = createInputDeviceContextForDevice(pad);
                inputDeviceContexts.put(id, device);
            }
            assignControllerNumberIfNeeded(device);
        }
        for (int i = 0; i < usbDeviceContexts.size(); i++) {
            assignControllerNumberIfNeeded(usbDeviceContexts.valueAt(i));
        }
        inputReady = true;
    }

    private boolean isPhysicalPad(GenericControllerContext device) {
        return device != defaultContext && (device instanceof UsbDeviceContext ||
                (device instanceof InputDeviceContext && ((InputDeviceContext) device).hasJoystickAxes));
    }"""),
        ("private void sendControllerInputPacket(GenericControllerContext originalContext) {",
         """private synchronized void sendControllerInputPacket(GenericControllerContext originalContext) {
        if (stopped || !inputReady) return;"""),
        ("context.sendControllerArrival();", """if (isPhysicalPad(context)) {
            triggerRefresh.beforeArrival(context.controllerNumber, getActiveControllerMask());
            context.sendControllerArrival();
        }"""),
        ("private void releaseControllerNumber(GenericControllerContext context) {",
         "private synchronized void releaseControllerNumber(GenericControllerContext context) {"),
        ("triggerRefresh.send(context.controllerNumber, getActiveControllerMask(),",
         """short active = getActiveControllerMask();
            // Even with an overlay or the single-controller setting, release
            // the old physical profile before the next user of this slot.
            if (isPhysicalPad(context)) active &= ~(1 << context.controllerNumber);
            triggerRefresh.send(context.controllerNumber, active,"""),
        # Keep local capability detection. Neither PS4 emulation on a G8 nor
        # motion sensors on the phone make the attached device a DualSense.
        ("""byte reportedType;
            if (type != MoonBridge.LI_CTYPE_PS && sensorManager != null) {
                // Override the detected controller type if we're emulating motion sensors on an Xbox controller
                Toast.makeText(activityContext, activityContext.getResources().getText(R.string.toast_controller_type_changed), Toast.LENGTH_LONG).show();
                reportedType = MoonBridge.LI_CTYPE_UNKNOWN;

                // Remember that we should enable the clickpad emulation combo (Select+LB) for this device
                needsClickpadEmulation = true;
            }
            else {
                // Report the true type to the host PC if we're not emulating motion sensors
                reportedType = type;
            }""",
         """byte reportedType = isDualSense(this) ? MoonBridge.LI_CTYPE_PS : MoonBridge.LI_CTYPE_XBOX;
            if (type != MoonBridge.LI_CTYPE_PS && sensorManager != null) {
                needsClickpadEmulation = true;
            }"""),
        ("device.getType(), device.getSupportedButtonFlags(), device.getCapabilities());",
         "MoonBridge.LI_CTYPE_XBOX, device.getSupportedButtonFlags(), device.getCapabilities());"),
    ])
