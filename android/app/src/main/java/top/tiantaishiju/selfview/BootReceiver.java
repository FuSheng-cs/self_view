package top.tiantaishiju.selfview;
import android.content.*;

public class BootReceiver extends BroadcastReceiver {
    @Override public void onReceive(Context c,Intent i){
        if(i==null||(!Intent.ACTION_BOOT_COMPLETED.equals(i.getAction())&&!Intent.ACTION_MY_PACKAGE_REPLACED.equals(i.getAction())))return;
        PendingResult pending=goAsync();Context app=c.getApplicationContext();
        new Thread(()->{try{Store s=new Store(app);boolean paired=s.paired(),enabled=s.prefs.getBoolean("enabled",false);s.close();if(!paired)return;UploadWorker.schedule(app);UploadWorker.now(app,"boot_or_update");if(enabled)RecorderState.tryLocation(app,false);}catch(Exception error){android.util.Log.w("SelfView","System recovery deferred: "+error.getClass().getSimpleName());}finally{pending.finish();}},"selfview-recovery").start();
    }
}
