package top.tiantaishiju.selfview;

import android.content.Context;
import androidx.work.*;
import java.util.concurrent.TimeUnit;

public class UploadWorker extends Worker {
    public UploadWorker(Context c,WorkerParameters p){super(c,p);}
    @Override public Result doWork(){String reason=getInputData().getString("reason");SyncEngine.Outcome outcome=SyncEngine.run(getApplicationContext(),reason==null?"periodic_upload":reason,this::isStopped);return outcome==SyncEngine.Outcome.RETRY?Result.retry():Result.success();}
    public static void schedule(Context c){
        WorkManager manager=WorkManager.getInstance(c);
        // UPDATE migrates already-installed 30-minute jobs without cancelling a running batch.
        manager.enqueueUniquePeriodicWork("selfview-usage",ExistingPeriodicWorkPolicy.UPDATE,new PeriodicWorkRequest.Builder(UsageWorker.class,15,TimeUnit.MINUTES).setBackoffCriteria(BackoffPolicy.EXPONENTIAL,1,TimeUnit.MINUTES).build());
        manager.enqueueUniquePeriodicWork("selfview-upload",ExistingPeriodicWorkPolicy.UPDATE,new PeriodicWorkRequest.Builder(UploadWorker.class,15,TimeUnit.MINUTES).setInputData(new Data.Builder().putString("reason","periodic_upload").build()).setConstraints(new Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()).setBackoffCriteria(BackoffPolicy.EXPONENTIAL,1,TimeUnit.MINUTES).build());
    }
    public static void now(Context c){now(c,"manual");}
    public static void now(Context c,String reason){WorkManager.getInstance(c).enqueueUniqueWork("selfview-send-now",ExistingWorkPolicy.KEEP,new OneTimeWorkRequest.Builder(UploadWorker.class).setInputData(new Data.Builder().putString("reason",reason).build()).setConstraints(new Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()).setBackoffCriteria(BackoffPolicy.EXPONENTIAL,1,TimeUnit.MINUTES).build());}
}
