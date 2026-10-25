package top.tiantaishiju.selfview;

import android.Manifest;
import android.app.*;
import android.content.*;
import android.content.pm.PackageManager;
import android.location.LocationManager;
import android.net.*;
import android.os.*;
import org.json.JSONObject;

public final class RecorderState {
    private RecorderState(){}
    public static boolean locationAllowed(Context c){return c.checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION)==PackageManager.PERMISSION_GRANTED;}
    public static boolean fine(Context c){return c.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)==PackageManager.PERMISSION_GRANTED;}
    public static boolean locationOn(Context c){try{LocationManager m=(LocationManager)c.getSystemService(Context.LOCATION_SERVICE);return Build.VERSION.SDK_INT>=28?m.isLocationEnabled():m.isProviderEnabled("gps")||m.isProviderEnabled("network");}catch(Exception e){return false;}}
    public static boolean network(Context c){ConnectivityManager cm=(ConnectivityManager)c.getSystemService(Context.CONNECTIVITY_SERVICE);NetworkCapabilities caps=cm.getNetworkCapabilities(cm.getActiveNetwork());return caps!=null&&caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET);}
    public static String locationHealth(Context c,SharedPreferences p){
        if(!p.getBoolean("enabled",false))return "paused";
        if(!locationAllowed(c))return "permission_denied";
        if(!locationOn(c))return "system_off";
        long sample=p.getLong("location_until",0),start=p.getLong("recording_started_at",0);
        if(LocationPolicy.sampleAge(sample,start,System.currentTimeMillis())>=LocationPolicy.staleAfter(p.getBoolean("location_moving",false)))return "stale";
        return sample>0&&sample>=start?"fresh":"waiting";
    }
    public static String locationDescription(Context c,SharedPreferences p){
        String health=locationHealth(c,p);
        if("stale".equals(health))return LocationService.running?"位置样本已过旧，正在尝试自动恢复；服务运行不代表已得到新位置":"位置样本已过旧，等待定位服务恢复";
        if("system_off".equals(health))return "系统定位已关闭；开启后恢复采样";
        if("permission_denied".equals(health))return "定位权限未开启；应用记录继续";
        if("paused".equals(health))return "记录已暂停";
        if(!p.getString("location_save_error","").isEmpty())return p.getString("location_save_error","");
        return p.getString("location_state","等待新的位置样本");
    }
    public static JSONObject snapshot(Context c,SharedPreferences p)throws Exception{
        ActivityManager am=(ActivityManager)c.getSystemService(Context.ACTIVITY_SERVICE);PowerManager pm=(PowerManager)c.getSystemService(Context.POWER_SERVICE);
        return new JSONObject().put("status_sampled_at",System.currentTimeMillis()/1000.0).put("collector","Self View Android").put("app_version",BuildConfig.VERSION_NAME).put("enabled",p.getBoolean("enabled",false))
            .put("network_collection_state",p.getString("network_collection_state","not_collected")).put("network_collected_at",p.getLong("network_collected_at",0)/1000.0)
            .put("permission_usage",UsageWorker.allowed(c)).put("permission_location",!locationAllowed(c)?"denied":fine(c)?"precise":"approximate").put("permission_background_location",Build.VERSION.SDK_INT<29||c.checkSelfPermission(Manifest.permission.ACCESS_BACKGROUND_LOCATION)==PackageManager.PERMISSION_GRANTED)
            .put("location_enabled",locationOn(c)).put("notification_enabled",((NotificationManager)c.getSystemService(Context.NOTIFICATION_SERVICE)).areNotificationsEnabled()).put("battery_exempt",pm.isIgnoringBatteryOptimizations(c.getPackageName())).put("background_restricted",Build.VERSION.SDK_INT>=28&&am.isBackgroundRestricted())
            .put("location_state",locationDescription(c,p)).put("location_service_running",LocationService.running).put("error",p.getString("usage_error","")).put("recovery_note",p.getString("recovery_note",""))
            .put("location_health",locationHealth(c,p)).put("location_interval_seconds",p.getLong("location_interval_ms",LocationPolicy.STATIC_INTERVAL)/1000)
            .put("location_backend",p.getString("location_backend","")).put("location_last_source",p.getString("location_last_source",""))
            .put("location_requested_at",p.getLong("location_requested_at",0)/1000.0).put("location_last_callback_at",p.getLong("location_last_callback_at",0)/1000.0)
            .put("location_last_saved_at",p.getLong("location_last_saved_at",0)/1000.0).put("location_last_recovery_at",p.getLong("location_last_recovery_at",0)/1000.0)
            .put("location_recovery_count",p.getInt("location_recovery_count",0)).put("location_gms_available",p.getBoolean("location_gms_available",false))
            .put("location_gms_error",p.getString("location_gms_error","")).put("location_native_error",p.getString("location_native_error",""))
            .put("location_save_error",p.getString("location_save_error","")).put("location_gps_burst_active",LocationService.running&&p.getLong("location_gps_until",0)>System.currentTimeMillis())
            .put("last_worker_at",p.getLong("worker_at",0)/1000.0).put("last_worker_reason",p.getString("worker_reason","尚未执行")).put("last_upload_attempt_at",p.getLong("attempt_at",0)/1000.0).put("location_service_seen_at",p.getLong("service_seen_at",0)/1000.0).put("upload_interval_minutes",15);
    }
    public static boolean tryLocation(Context c,boolean visible){
        Store s=new Store(c);try{
            if(!s.prefs.getBoolean("enabled",false))return false;
            if(!locationAllowed(c)){s.prefs.edit().putString("location_state","定位权限未开启；应用记录继续").apply();return false;}
            if(!locationOn(c)){s.prefs.edit().putString("location_state","系统定位已关闭；应用记录继续").apply();return false;}
            if(LocationService.running){
                if("stale".equals(locationHealth(c,s.prefs)))try{c.startService(new Intent(c,LocationService.class).setAction("maintain"));}catch(Exception ignored){}
                return true;
            }
            if(!visible&&Build.VERSION.SDK_INT>=29&&c.checkSelfPermission(Manifest.permission.ACCESS_BACKGROUND_LOCATION)!=PackageManager.PERMISSION_GRANTED){s.prefs.edit().putString("location_state","需要打开客户端恢复定位，或允许始终定位；应用记录继续").apply();return false;}
            try{s.prefs.edit().putString("location_state","已请求恢复定位，等待系统启动").apply();c.startForegroundService(new Intent(c,LocationService.class));return true;}catch(Exception e){s.prefs.edit().putString("location_state","系统限制了后台定位恢复，请打开客户端；应用记录继续").apply();return false;}
        }finally{s.close();}
    }
}
