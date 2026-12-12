using System;
using System.Collections.Generic;
using Robot;
using UnityEngine;
using UnityEngine.XR;

// Drop into Assets/Scripts/Rebot/. Installs itself; no scene or input mapping edits.
public sealed class RebotGripperContactHaptics : MonoBehaviour
{
    [Serializable] private sealed class Pulse
    {
        public int version;
        public string session_id;
        public long event_id;
        public string hand;
        public float amplitude;
        public int duration_ms;
    }

    private static RebotGripperContactHaptics instance;
    private readonly float[] until = new float[2];
    private readonly float[] lastPulse = { -100f, -100f };
    private readonly Dictionary<string, long> sequences = new Dictionary<string, long>();
    private readonly Queue<string> sessionOrder = new Queue<string>();
    private TcpHandler connection;
    private bool paused;
    private bool focused = true;

    [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
    private static void Install()
    {
        if (instance != null) return;
        var go = new GameObject("Rebot Gripper Contact Haptics");
        instance = go.AddComponent<RebotGripperContactHaptics>();
        DontDestroyOnLoad(go);
    }

    private void OnEnable() { TcpHandler.ReceiveFunctionEvent += Receive; }
    private void OnDisable()
    {
        TcpHandler.ReceiveFunctionEvent -= Receive;
        StopAll();
    }
    private bool Connected()
    {
        if (connection == null) connection = FindObjectOfType<TcpHandler>();
        return connection != null && connection.State == SocketState.WORKING;
    }
    private static InputDevice Hand(int side)
    {
        return InputDevices.GetDeviceAtXRNode(side == 0 ? XRNode.LeftHand : XRNode.RightHand);
    }
    private void Stop(int side)
    {
        if (until[side] > 0) Hand(side).StopHaptics();
        until[side] = 0;
    }
    private void StopAll() { Stop(0); Stop(1); }
    private void OnApplicationPause(bool value) { paused = value; if (value) StopAll(); }
    private void OnApplicationFocus(bool value) { focused = value; if (!value) StopAll(); }
    private void Update()
    {
        if (paused || !focused || !Connected()) { StopAll(); return; }
        for (int i = 0; i < 2; ++i)
            if (until[i] > 0 && Time.realtimeSinceStartup >= until[i]) Stop(i);
    }
    private void Receive(string functionName, string value)
    {
        if (functionName != "RebotGripperContactHaptic" || paused || !focused || !Connected()) return;
        if (string.IsNullOrEmpty(value) || value.Length > 1024) return;
        Pulse p;
        try { p = JsonUtility.FromJson<Pulse>(value); }
        catch (Exception) { return; }
        if (p == null || p.version != 1 || string.IsNullOrEmpty(p.session_id)
            || p.session_id.Length > 64 || p.event_id <= 0
            || (p.hand != "left" && p.hand != "right")
            || float.IsNaN(p.amplitude) || float.IsInfinity(p.amplitude)
            || p.amplitude <= 0 || p.amplitude > 1 || p.duration_ms < 1 || p.duration_ms > 200) return;
        long previous;
        if (sequences.TryGetValue(p.session_id, out previous) && p.event_id <= previous) return;
        // Keep a bounded recent-session cache across reconnects to reject duplicate pulses.
        if (!sequences.ContainsKey(p.session_id))
        {
            if (sequences.Count >= 32) sequences.Remove(sessionOrder.Dequeue());
            sessionOrder.Enqueue(p.session_id);
        }
        sequences[p.session_id] = p.event_id;
        int side = p.hand == "left" ? 0 : 1;
        float now = Time.realtimeSinceStartup;
        if (now - lastPulse[side] < .25f) return;
        InputDevice device = Hand(side);
        HapticCapabilities capabilities;
        if (!device.isValid || !device.TryGetHapticCapabilities(out capabilities)
            || !capabilities.supportsImpulse || capabilities.numChannels < 1) return;
        if (device.SendHapticImpulse(0, p.amplitude, p.duration_ms / 1000f))
        {
            lastPulse[side] = now;
            until[side] = now + p.duration_ms / 1000f;
        }
    }
}
