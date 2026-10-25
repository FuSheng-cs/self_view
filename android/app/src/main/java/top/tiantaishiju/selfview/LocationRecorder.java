package top.tiantaishiju.selfview;

import android.location.Location;
import org.json.JSONObject;

/** Preserve late, real samples; deduplicate using the existing stable record identity. */
final class LocationRecorder {
    private LocationRecorder(){}
    static boolean persist(Store store,Location p,String source,long now)throws Exception{
        if(!store.prefs.getBoolean("enabled",false)||!LocationPolicy.valid(p,now,store.prefs.getLong("recording_started_at",0)))return false;
        String id=Store.hash(p.getTime()+":"+p.getLatitude()+":"+p.getLongitude());
        JSONObject point=new JSONObject().put("id",id).put("ts",p.getTime()/1000.0).put("lat",p.getLatitude())
            .put("lon",p.getLongitude()).put("accuracy",p.getAccuracy()).put("provider",source);
        if(p.hasSpeed()&&Float.isFinite(p.getSpeed()))point.put("speed",Math.max(0,p.getSpeed()));
        // A durable write precedes progress, so storage errors cannot claim a saved location.
        store.put("positions",point);
        long old=store.prefs.getLong("location_until",0);
        android.content.SharedPreferences.Editor edit=store.prefs.edit().putLong("location_last_saved_at",now);
        if(p.getTime()>old)edit.putLong("location_until",p.getTime()).putFloat("location_accuracy",p.getAccuracy())
            .putString("location_last_source",source).putString("location_save_error","");
        edit.commit();return true;
    }
}
