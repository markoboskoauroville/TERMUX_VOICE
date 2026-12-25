import android.content.AttributionSource;
import android.content.Context;
import android.content.ContextWrapper;
import android.media.AudioAttributes;
import android.media.AudioFocusRequest;
import android.media.AudioManager;
import android.media.AudioPlaybackConfiguration;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import android.os.Process;
import android.os.SystemClock;
import java.io.BufferedReader;
import java.io.InputStreamReader;

/**
 * The media pauses while the phone's voice speaks (Marko, 25.12.2026). voiced.py runs this with app_process inside Termux
 * and talks to it by lines: "on" before the first sound, "off" after the last. Answers one line to each:
 *   on  -> focus (paused by audio focus) | key (paused by the media key) | none (nothing played) | busy (call or recording)
 *   off -> off
 * Only what plays is paused. If this process or voiced dies, stdin closes or Android sees the binder die: the focus goes back.
 */
public class MediaHold {
    static class Ctx extends ContextWrapper {
        Ctx(Context c) { super(c); }
        @Override public String getPackageName() { return "com.termux"; }
        @Override public String getOpPackageName() { return "com.termux"; }
        @Override public String getAttributionTag() { return null; }
        @Override public Context getApplicationContext() { return this; }
        @Override public AttributionSource getAttributionSource() {
            return new AttributionSource.Builder(Process.myUid()).setPackageName("com.termux").build();
        }
    }

    static AudioManager am;
    static AudioFocusRequest req;
    static boolean key;

    static boolean playing() {
        for (AudioPlaybackConfiguration c : am.getActivePlaybackConfigurations()) {
            int u = c.getAudioAttributes().getUsage();
            if (u == AudioAttributes.USAGE_MEDIA || u == AudioAttributes.USAGE_GAME) return true;
        }
        return false;
    }

    static boolean silentWithin(long ms) {
        long end = SystemClock.uptimeMillis() + ms;
        while (playing()) {
            if (SystemClock.uptimeMillis() > end) return false;
            SystemClock.sleep(50);
        }
        return true;
    }

    /** the system's own command, over pipes (from Termux it refuses files and terminals); play | pause, never a toggle */
    static void press(String key) {
        try {
            java.lang.Process p = new ProcessBuilder("/system/bin/cmd", "media_session", "dispatch", key).start();
            p.getOutputStream().close();
            p.waitFor(2, java.util.concurrent.TimeUnit.SECONDS);
        } catch (Exception e) { System.err.println("key: " + e); }
    }

    static String on(Handler h) {
        if (req != null || key) return key ? "key" : "focus";
        if (am.getMode() != AudioManager.MODE_NORMAL || !am.getActiveRecordingConfigurations().isEmpty()) return "busy";
        if (!playing()) return "none";
        AudioFocusRequest r = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
            .setAudioAttributes(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ASSISTANT)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
            .setOnAudioFocusChangeListener(x -> { }, h).build();
        int got = AudioManager.AUDIOFOCUS_REQUEST_FAILED;
        try { got = am.requestAudioFocus(r); } catch (RuntimeException e) { System.err.println("focus: " + e); }
        if (got == AudioManager.AUDIOFOCUS_REQUEST_GRANTED) {
            if (silentWithin(1000)) { req = r; return "focus"; }
            am.abandonAudioFocusRequest(r);      // it only got quieter: the key instead
        }
        press("pause");
        key = true;
        silentWithin(1000);
        return "key";
    }

    static void off() {
        if (req != null) am.abandonAudioFocusRequest(req);
        if (key) press("play");
        req = null;
        key = false;
    }

    public static void main(String[] a) throws Exception {
        Looper.prepareMainLooper();
        Object at = Class.forName("android.app.ActivityThread").getMethod("systemMain").invoke(null);
        Context sys = (Context) at.getClass().getMethod("getSystemContext").invoke(at);
        am = AudioManager.class.getConstructor(Context.class).newInstance(new Ctx(sys));
        HandlerThread t = new HandlerThread("focus");
        t.start();
        Handler h = new Handler(t.getLooper());
        BufferedReader in = new BufferedReader(new InputStreamReader(System.in));
        System.out.println("ready");
        try {
            for (String s; (s = in.readLine()) != null; ) {
                if (s.equals("on")) System.out.println(on(h));
                else if (s.equals("off")) { off(); System.out.println("off"); }
            }
        } finally {
            off();
        }
        System.exit(0);
    }
}
