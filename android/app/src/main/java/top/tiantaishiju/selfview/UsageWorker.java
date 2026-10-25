package top.tiantaishiju.selfview;

import android.app.AppOpsManager;
import android.app.usage.*;
import android.content.Context;
import android.os.*;
import androidx.work.*;
import org.json.JSONObject;
import java.util.*;

public class UsageWorker extends Worker {
    public UsageWorker(Context c,WorkerParameters p){super(c,p);}
    public static boolean allowed(Context c){AppOpsManager ops=(AppOpsManager)c.getSystemService(Context.APP_OPS_SERVICE);return ops.checkOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS,android.os.Process.myUid(),c.getPackageName())==AppOpsManager.MODE_ALLOWED;}
    public static synchronized void collect(Context context) throws Exception {
        completePendingPause(context);
        Store state=new Store(context);boolean enabled=state.prefs.getBoolean("enabled",false);state.close();
        if(enabled)collectUntil(context,System.currentTimeMillis());
    }
    public static synchronized void resume(Context context){
        try{completePendingPause(context);}catch(Exception e){throw new IllegalStateException("暂停边界尚未保存，请稍后重试",e);}
        Store state=new Store(context);long now=System.currentTimeMillis();
        android.content.SharedPreferences.Editor edit=state.prefs.edit().putBoolean("enabled",true).putBoolean("ever_started",true).putLong("recording_started_at",now);
        if(state.prefs.getBoolean("was_paused",false))edit.putLong("usage_floor",now).putLong("usage_cursor",now);
        edit.commit();state.close();
    }
    public static synchronized void finishPause(Context context,long until) throws Exception {
        Store state=new Store(context);
        try{
            collectUntil(context,until);
            state.put("events",new JSONObject().put("id",Store.hash("recording-paused:"+until)).put("ts",until/1000.0).put("app","").put("label","").put("kind","lock").put("instance",""));
            state.prefs.edit().putBoolean("was_paused",true).putLong("usage_floor",until).putLong("usage_cursor",until).putLong("pause_pending_at",0).commit();
        }finally{state.close();}
    }
    public static synchronized long requestPause(Context c){Store s=new Store(c);try{if(!s.prefs.getBoolean("enabled",false)&&s.prefs.getBoolean("was_paused",false))return s.prefs.getLong("pause_pending_at",0)>0?s.prefs.getLong("pause_pending_at",0):s.prefs.getLong("usage_floor",System.currentTimeMillis());long now=System.currentTimeMillis();if(!s.prefs.edit().putBoolean("enabled",false).putBoolean("was_paused",true).putLong("pause_pending_at",now).putString("location_state","记录已暂停").commit())throw new IllegalStateException("暂停状态保存未完成");return now;}finally{s.close();}}
    public static synchronized void completePendingPause(Context c)throws Exception{Store s=new Store(c);long until=s.prefs.getLong("pause_pending_at",0);s.close();if(until>0)finishPause(c,until);}
    private static void collectUntil(Context context,long now) throws Exception {
        Store store=new Store(context);
        try{
            if(!allowed(context)){
                if((store.prefs.getBoolean("usage_permission_seen",false)||store.prefs.getLong("usage_until",0)>0)&&!store.prefs.getBoolean("usage_permission_gap",false)){
                    long boundary=store.prefs.getLong("usage_until",now);
                    store.put("events",new JSONObject().put("id",Store.hash("permission-gap:"+boundary)).put("ts",boundary/1000.0).put("app","").put("label","").put("kind","lock").put("instance",""));
                    store.prefs.edit().putBoolean("usage_permission_gap",true).commit();
                }
                store.prefs.edit().putString("usage_error","使用情况权限未开启，应用采集已停止；已有数据保留").commit();return;
            }
            if(store.prefs.getBoolean("usage_permission_gap",false))store.prefs.edit().putLong("usage_floor",now).putLong("usage_cursor",now).putBoolean("usage_permission_gap",false).putString("recovery_note","使用情况权限已恢复，未授权期间未回补").commit();
            store.prefs.edit().putBoolean("usage_permission_seen",true).commit();
            if(!((UserManager)context.getSystemService(Context.USER_SERVICE)).isUserUnlocked())return;
            long previous=store.prefs.getLong("usage_cursor",now-86400000L);
            long from=Math.max(store.prefs.getLong("usage_floor",0),Math.max(now-2*86400000L,previous-600000L));
            UsageEvents events=((UsageStatsManager)context.getSystemService(Context.USAGE_STATS_SERVICE)).queryEvents(from,now);
            if(events==null){store.prefs.edit().putString("usage_error","系统暂未提供使用事件").apply();return;}
            android.database.sqlite.SQLiteDatabase db=store.getWritableDatabase();db.beginTransaction();
            try{
                UsageEvents.Event event=new UsageEvents.Event();Map<String,String> labels=new HashMap<>();
                while(events.hasNextEvent()){
                    events.getNextEvent(event);int type=event.getEventType();String kind;
                    switch(type){case 1:kind="resume";break;case 2:kind="pause";break;case 15:kind="screen_on";break;case 16:kind="screen_off";break;case 17:kind="lock";break;case 18:kind="unlock";break;case 26:kind="shutdown";break;case 27:kind="startup";break;default:continue;}
                    String pkg=event.getPackageName()==null?"":event.getPackageName();String instance=event.getClassName()==null?"":event.getClassName();
                    String label=labels.get(pkg);if(label==null){try{label=context.getPackageManager().getApplicationLabel(context.getPackageManager().getApplicationInfo(pkg,0)).toString();}catch(Exception ignored){label=pkg;}labels.put(pkg,label);}
                    String id=Store.hash(event.getTimeStamp()+":"+pkg+":"+type+":"+instance+":"+event.getClassName());
                    store.put("events",new JSONObject().put("id",id).put("ts",event.getTimeStamp()/1000.0).put("app",pkg).put("label",label).put("kind",kind).put("instance",instance));
                }
                db.setTransactionSuccessful();
            }finally{db.endTransaction();}
            store.prefs.edit().putLong("usage_cursor",now).putLong("usage_until",now).putString("usage_error",previous<now-2*86400000L?"长时间未采集，部分旧事件可能已被系统清理":"").commit();
        }finally{store.close();}
    }
    @Override public Result doWork(){Context c=getApplicationContext();Store s=new Store(c);boolean enabled=s.prefs.getBoolean("enabled",false);s.close();try{completePendingPause(c);if(enabled){collect(c);RecorderState.tryLocation(c,false);UploadWorker.now(c,"periodic_collect");}return Result.success();}catch(Exception e){Store st=new Store(c);st.prefs.edit().putString("usage_error","应用采集暂未完成，记录保留并稍后重试").commit();st.close();return Result.retry();}}
}
