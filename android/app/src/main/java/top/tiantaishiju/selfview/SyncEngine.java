package top.tiantaishiju.selfview;

import android.content.Context;
import android.os.*;
import java.util.concurrent.locks.ReentrantLock;
import java.util.function.BooleanSupplier;

/** One collection-before-upload path for scheduled work and the foreground watchdog. */
public final class SyncEngine {
    public enum Outcome { SUCCESS, RETRY, BLOCKED }
    private static final ReentrantLock LOCK=new ReentrantLock();
    public static final long INTERVAL=15*60*1000L;
    private SyncEngine(){}
    public static boolean due(Context c){
        Store s=new Store(c);try{return s.paired()&&s.prefs.getBoolean("enabled",false)&&s.prefs.getString("sync_blocked","").isEmpty()&&System.currentTimeMillis()-s.prefs.getLong("uploaded",0)>=INTERVAL&&System.currentTimeMillis()>=s.prefs.getLong("retry_not_before",0);}finally{s.close();}
    }
    public static Outcome run(Context context,String reason,BooleanSupplier stopped){
        if(!((UserManager)context.getSystemService(Context.USER_SERVICE)).isUserUnlocked())return Outcome.RETRY;
        if(!LOCK.tryLock())return Outcome.SUCCESS;
        Store s=null;
        try{
            s=new Store(context);
            if(!s.paired())return Outcome.SUCCESS;
            long now=System.currentTimeMillis();boolean manual="manual".equals(reason);
            s.prefs.edit().putLong("worker_at",now).putString("worker_reason",reason).commit();
            try{UsageWorker.collect(context);}catch(Exception error){s.prefs.edit().putString("usage_error","应用补读暂未完成，已有数据仍会上传").commit();}
            NetworkCollector.collect(context);
            RecorderState.tryLocation(context,false);
            if(!manual&&!s.prefs.getString("sync_blocked","").isEmpty())return Outcome.BLOCKED;
            if(now<s.prefs.getLong("retry_not_before",0)&&(!manual||s.prefs.getBoolean("server_retry_after",false)))return Outcome.RETRY;
            if(!RecorderState.network(context)){s.prefs.edit().putString("upload_error","网络暂不可用，可能离线或被系统限制后台联网；记录保留并自动重试").commit();return Outcome.RETRY;}
            long deadline=SystemClock.elapsedRealtime()+60000;
            for(int batch=0;batch<8;batch++){
                if(stopped.getAsBoolean()||(batch>0&&deadline-SystemClock.elapsedRealtime()<30000))return Outcome.RETRY;
                s.prefs.edit().putLong("attempt_at",System.currentTimeMillis()).commit();
                s.upload();
                if(s.count()==0&&!s.hasPending()&&s.prefs.getLong("last_ack_snapshot_at",0)>=now){s.prefs.edit().putInt("failure_count",0).putBoolean("server_retry_after",false).commit();return Outcome.SUCCESS;}
            }
            return Outcome.RETRY;
        }catch(Store.HttpFailure failure){
            if(failure.permanent()){
                String message=failure.code==401?"设备凭据已失效；请在网站为原设备生成修复配对码，本机记录会保留":"上传需要检查（HTTP "+failure.code+"）；本机记录已保留，可检查服务器、设备时间后重试";
                s.prefs.edit().putString("upload_error",message).putString("sync_blocked",failure.code==401?"credentials":"request").commit();return Outcome.BLOCKED;
            }
            backoff(s,failure.retryDelay,"服务器暂时不可用（HTTP "+failure.code+"），保留数据并自动重试");return Outcome.RETRY;
        }catch(java.security.GeneralSecurityException failure){
            s.prefs.edit().putString("sync_blocked","credentials").putString("upload_error","设备凭据暂时无法解密，请为原设备重新配对；记录不会清空").commit();return Outcome.BLOCKED;
        }catch(Exception failure){if(s!=null)backoff(s,0,"网络、服务器或本机存储暂不可用，记录保留并稍后重试");return Outcome.RETRY;}
        finally{try{if(s!=null)s.close();}finally{LOCK.unlock();}}
    }
    private static void backoff(Store s,long serverDelay,String message){int count=Math.min(8,s.prefs.getInt("failure_count",0)+1);long delay=Math.max(serverDelay,Math.min(4*60*60*1000L,60000L*(1L<<Math.min(8,count-1))));s.prefs.edit().putInt("failure_count",count).putBoolean("server_retry_after",serverDelay>0).putLong("retry_not_before",System.currentTimeMillis()+delay).putString("upload_error",message).commit();}
}
