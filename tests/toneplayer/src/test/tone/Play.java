package test.tone;
import android.app.*;
import android.content.Intent;
import android.media.*;
import android.media.session.*;
import android.os.IBinder;

/** A quiet looping tone with a media session. stubborn=true ignores audio focus (then only the media key stops it). */
public class Play extends Service {
    AudioTrack t; MediaSession s; AudioManager am; AudioFocusRequest f; boolean stubborn, resume;
    @Override public IBinder onBind(Intent i) { return null; }
    @Override public void onCreate() {
        am = getSystemService(AudioManager.class);
        int r = 22050; short[] d = new short[r];
        for (int i = 0; i < r; i++) d[i] = (short) (300 * Math.sin(2 * Math.PI * 220 * i / r));
        AudioAttributes a = new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA).setContentType(AudioAttributes.CONTENT_TYPE_MUSIC).build();
        t = new AudioTrack.Builder().setAudioAttributes(a).setTransferMode(AudioTrack.MODE_STATIC).setBufferSizeInBytes(2 * r)
            .setAudioFormat(new AudioFormat.Builder().setSampleRate(r).setEncoding(AudioFormat.ENCODING_PCM_16BIT).setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build()).build();
        t.write(d, 0, r); t.setLoopPoints(0, r, -1);
        f = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN).setAudioAttributes(a).setOnAudioFocusChangeListener(c -> {
            if (stubborn) return;
            if (c == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT) { resume = t.getPlayState() == AudioTrack.PLAYSTATE_PLAYING; pause(); }
            else if (c == AudioManager.AUDIOFOCUS_LOSS) { resume = false; pause(); }
            else if (c == AudioManager.AUDIOFOCUS_GAIN && resume) { resume = false; play(); }
        }).build();
        s = new MediaSession(this, "tone");
        s.setCallback(new MediaSession.Callback() {
            @Override public void onPlay() { am.requestAudioFocus(f); play(); }
            @Override public void onPause() { resume = false; pause(); }
        });
        s.setActive(true);
        NotificationManager nm = getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel("t", "tone", NotificationManager.IMPORTANCE_LOW));
        startForeground(1, new Notification.Builder(this, "t").setSmallIcon(android.R.drawable.ic_media_play).setContentTitle("tone").build());
    }
    @Override public int onStartCommand(Intent i, int x, int y) {
        stubborn = i != null && i.getBooleanExtra("stubborn", false);
        resume = false; am.requestAudioFocus(f); play();
        return START_NOT_STICKY;
    }
    void play() { t.play(); state(PlaybackState.STATE_PLAYING); }
    void pause() { t.pause(); state(PlaybackState.STATE_PAUSED); }
    void state(int st) {
        s.setPlaybackState(new PlaybackState.Builder().setActions(PlaybackState.ACTION_PLAY | PlaybackState.ACTION_PAUSE | PlaybackState.ACTION_PLAY_PAUSE)
            .setState(st, 0, st == PlaybackState.STATE_PLAYING ? 1 : 0).build());
    }
}
