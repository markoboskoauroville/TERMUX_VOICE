package test.tone;
public class Main extends android.app.Activity {
    @Override protected void onCreate(android.os.Bundle b) { super.onCreate(b); go(getIntent()); }
    @Override protected void onNewIntent(android.content.Intent i) { go(i); }
    void go(android.content.Intent i) {
        startForegroundService(new android.content.Intent(this, Play.class).putExtras(i));
        moveTaskToBack(true);
    }
}
