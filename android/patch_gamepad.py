"""Bind one Android DualSense to its actual Moonlight slot and active Game."""


def apply(java, modify):
    modify("binding/input/ControllerHandler.java", [
        ("private final SparseArray<InputDeviceContext> inputDeviceContexts = new SparseArray<>();",
         """private final SparseArray<InputDeviceContext> inputDeviceContexts = new SparseArray<>();
    public cn.home.streamgateway.StreamTriggers homeTriggers;"""),
        ("context.assignedControllerNumber = true;", """context.assignedControllerNumber = true;
        if (homeTriggers != null && context instanceof InputDeviceContext
                && ((InputDeviceContext) context).hasJoystickAxes && context.vendorId == 0x054c
                && (context.productId == 0x0ce6 || context.productId == 0x0df2)) {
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
        ("                attachControls();", """                attachControls();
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
