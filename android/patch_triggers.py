"""Forward Moonlight 12.2's existing 0x5503 callback to the active Game."""


_CALLBACK = """static void BridgeClSetAdaptiveTriggers(uint16_t controller, uint8_t flags,
                                        uint8_t leftType, uint8_t rightType,
                                        uint8_t* left, uint8_t* right) {
    flags &= DS_EFFECT_LEFT_TRIGGER | DS_EFFECT_RIGHT_TRIGGER;
    if (!flags || controller >= 16 || !left || !right) return;

    // CtrlAsyncCb owns these buffers only until this callback returns. Give
    // Java two independent copies, never references into the native queue.
    JNIEnv* env = GetThreadEnv();
    if (!env || (*env)->ExceptionCheck(env)) return;
    jbyteArray l = NULL, r = NULL;
    l = (*env)->NewByteArray(env, DS_EFFECT_PAYLOAD_SIZE);
    if (!l) goto done;
    r = (*env)->NewByteArray(env, DS_EFFECT_PAYLOAD_SIZE);
    if (!r) goto done;
    (*env)->SetByteArrayRegion(env, l, 0, DS_EFFECT_PAYLOAD_SIZE, (const jbyte*)left);
    if ((*env)->ExceptionCheck(env)) goto done;
    (*env)->SetByteArrayRegion(env, r, 0, DS_EFFECT_PAYLOAD_SIZE, (const jbyte*)right);
    if ((*env)->ExceptionCheck(env)) goto done;
    (*env)->CallStaticVoidMethod(env, GlobalBridgeClass, BridgeClSetAdaptiveTriggersMethod,
            (jint)controller, (jint)flags, (jint)leftType, (jint)rightType, l, r);
done:
    // A failed optional effect must not poison the next callback on this
    // long-lived attached thread. Local references are not freed between calls.
    if ((*env)->ExceptionCheck(env)) (*env)->ExceptionClear(env);
    if (r) (*env)->DeleteLocalRef(env, r);
    if (l) (*env)->DeleteLocalRef(env, l);
}

"""


def _replace_once(path, changes):
    source = path.read_text(encoding="utf-8")
    for before, after in changes:
        if source.count(before) != 1:
            raise ValueError(f"Unexpected upstream {path.name}: {before[:60]}")
        source = source.replace(before, after)
    path.write_text(source, encoding="utf-8", newline="\n")


def apply_native(core):
    # The control header has already been converted to V1. Reject incomplete
    # 0x5503 messages before the upstream reader can turn missing bytes into zeros.
    marker = "    LC_ASSERT(needsAsyncCallback(ctlHdr->type));"
    dispatch = "static bool needsAsyncCallback(unsigned short packetType) {"
    _replace_once(core / "moonlight-common-c/src/ControlStream.c", [
        (dispatch, """static bool isAdaptiveTriggerPacket(unsigned short packetType) {
    // Only the encrypted Gen7 table contains the adaptive trigger extension.
    return packetTypes == packetTypesGen7Enc &&
           packetType == packetTypesGen7Enc[IDX_DS_ADAPTIVE_TRIGGERS];
}

""" + dispatch),
        ("packetType == packetTypes[IDX_DS_ADAPTIVE_TRIGGERS];", "isAdaptiveTriggerPacket(packetType);"),
        ("else if (ctlHdr->type == packetTypes[IDX_DS_ADAPTIVE_TRIGGERS]){",
         "else if (isAdaptiveTriggerPacket(ctlHdr->type)) {"),
        (marker, marker + """
    if (isAdaptiveTriggerPacket(ctlHdr->type) &&
            packetLength < (int)sizeof(*ctlHdr) + 5 + 2 * DS_EFFECT_PAYLOAD_SIZE) {
        return;
    }"""),
    ])
    declaration = "static jmethodID BridgeClRumbleTriggersMethod;"
    lookup = '    BridgeClRumbleTriggersMethod = (*env)->GetStaticMethodID(env, clazz, "bridgeClRumbleTriggers", "(SSS)V");'
    rumble = "void BridgeClRumbleTriggers("
    registration = "        .rumbleTriggers = BridgeClRumbleTriggers,"
    _replace_once(core / "callbacks.c", [
        (declaration, declaration + "\nstatic jmethodID BridgeClSetAdaptiveTriggersMethod;"),
        (lookup, lookup + '\n    BridgeClSetAdaptiveTriggersMethod = (*env)->GetStaticMethodID('
                          'env, clazz, "bridgeClSetAdaptiveTriggers", "(IIII[B[B)V");'),
        (rumble, _CALLBACK + rumble),
        (registration, registration + "\n        .setAdaptiveTriggers = BridgeClSetAdaptiveTriggers,"),
    ])


def apply(java, modify):
    bridge = "    public static void bridgeClRumbleTriggers("
    modify("nvstream/jni/MoonBridge.java", [
        ("private static NvConnectionListener connectionListener;",
         "private static volatile NvConnectionListener connectionListener;"),
        (bridge, """    public static void bridgeClSetAdaptiveTriggers(int controller, int flags,
            int leftType, int rightType, byte[] left, byte[] right) {
        // stopConnection joins CtrlAsyncCb before the next setupBridge. Snapshot
        // once and dispatch directly to this Game's queue; never look up a newer
        // listener from a posted task or take MoonBridge.class during teardown.
        NvConnectionListener owner = connectionListener;
        flags &= 0x0c;
        if (!(owner instanceof com.limelight.Game) || controller < 0 || controller >= 16 || flags == 0
                || left == null || right == null || left.length != 10 || right.length != 10) return;
        ((com.limelight.Game)owner).homeAdaptiveTriggers(controller, flags, leftType, rightType, left, right);
    }

""" + bridge),
    ])
    rumble = "    @Override\n    public void rumbleTriggers("
    modify("Game.java", [
        (rumble, """    public void homeAdaptiveTriggers(int controller, int flags,
            int leftType, int rightType, byte[] left, byte[] right) {
        homeTriggers.accept(controller, flags, leftType, rightType, left, right);
    }

""" + rumble),
    ])
