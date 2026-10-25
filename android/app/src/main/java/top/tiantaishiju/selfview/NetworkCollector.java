package top.tiantaishiju.selfview;

import android.app.usage.NetworkStats;
import android.app.usage.NetworkStatsManager;
import android.content.Context;
import android.net.ConnectivityManager;
import android.os.SystemClock;
import org.json.*;
import java.util.*;

/** Historical OS byte buckets only. No VPN, packet capture or subscriber identifiers. */
public final class NetworkCollector {
    private NetworkCollector(){}
    public static synchronized void collect(Context context){
        Store store=new Store(context);
        try{
            long now=System.currentTimeMillis();
            if(!store.prefs.getBoolean("enabled",false))return;
            if(!UsageWorker.allowed(context)){
                store.prefs.edit().putString("network_collection_state","permission_denied").putBoolean("network_permission_gap",true).commit();return;
            }
            if(store.prefs.getBoolean("network_permission_gap",false))store.prefs.edit().putLong("network_floor",now).putBoolean("network_permission_gap",false).commit();
            if(now-store.prefs.getLong("network_attempt_at",0)<15*60000L)return;
            store.prefs.edit().putLong("network_attempt_at",now).commit();
            long floor=Math.max(store.prefs.getLong("usage_floor",0),store.prefs.getLong("network_floor",0));
            long from=Math.max(floor,now-36*3600000L),deadline=SystemClock.elapsedRealtime()+10000;
            NetworkStatsManager manager=(NetworkStatsManager)context.getSystemService(Context.NETWORK_STATS_SERVICE);
            Map<String,JSONObject> rows=new LinkedHashMap<>();boolean partial=false,denied=false;int seen=0,successful=0;
            for(int type:new int[]{ConnectivityManager.TYPE_WIFI,ConnectivityManager.TYPE_MOBILE}){
                if(SystemClock.elapsedRealtime()>=deadline){partial=true;break;}
                // null requests all mobile subscriptions / Wi-Fi; do not request READ_PHONE_STATE.
                NetworkStats stats;
                try{stats=manager.queryDetails(type,null,from,now);}
                catch(SecurityException error){partial=true;denied=true;continue;}
                catch(Exception error){partial=true;continue;}
                if(stats==null){partial=true;continue;}
                successful++;
                try{
                    NetworkStats.Bucket bucket=new NetworkStats.Bucket();
                    while(stats.hasNextBucket()){
                        if(++seen>20000||rows.size()>=4000||SystemClock.elapsedRealtime()>=deadline){partial=true;break;}
                        stats.getNextBucket(bucket);
                        if(bucket.getUid()<10000||bucket.getTag()!=NetworkStats.Bucket.TAG_NONE||bucket.getStartTimeStamp()<from||bucket.getEndTimeStamp()>now||bucket.getEndTimeStamp()<=bucket.getStartTimeStamp())continue;
                        if(bucket.getRxBytes()<0||bucket.getTxBytes()<0||bucket.getRxBytes()+bucket.getTxBytes()==0)continue;
                        String[] packages=context.getPackageManager().getPackagesForUid(bucket.getUid());
                        String label="";String app=packages!=null&&packages.length==1?packages[0]:"";
                        if(!app.isEmpty())try{label=context.getPackageManager().getApplicationLabel(context.getPackageManager().getApplicationInfo(app,0)).toString();}catch(Exception ignored){label=app;}
                        JSONObject row=window(type,bucket.getUid(),bucket.getStartTimeStamp(),bucket.getEndTimeStamp(),bucket.getRxBytes(),bucket.getTxBytes(),now,packages,label);
                        String id=row.getString("id");JSONObject previous=rows.get(id);
                        if(previous!=null){row.put("rx_bytes",previous.getLong("rx_bytes")+row.getLong("rx_bytes"));row.put("tx_bytes",previous.getLong("tx_bytes")+row.getLong("tx_bytes"));}
                        rows.put(id,row);
                    }
                }finally{stats.close();}
            }
            if(!UsageWorker.allowed(context)){store.prefs.edit().putString("network_collection_state","permission_denied").putBoolean("network_permission_gap",true).commit();return;}
            for(JSONObject row:rows.values())store.putNetwork(row,now);
            store.prefs.edit().putLong("network_collected_at",now).putString("network_collection_state",denied&&successful==0?"permission_denied":partial?"partial":rows.isEmpty()?"no_buckets":"available").commit();
        }catch(SecurityException error){store.prefs.edit().putString("network_collection_state","permission_denied").putBoolean("network_permission_gap",true).commit();}
        catch(Exception error){store.prefs.edit().putString("network_collection_state","unavailable").commit();}
        finally{store.close();}
    }
    static JSONObject window(int type,int uid,long start,long end,long rx,long tx,long now,String[] packages,String label)throws Exception{
        String network=type==ConnectivityManager.TYPE_WIFI?"wifi":"mobile";
        String subject=network+":"+uid;String id="android-net:"+Store.hash(subject+":"+start+":"+end);
        String[] names=packages==null?new String[0]:packages.clone();Arrays.sort(names);
        JSONArray candidates=new JSONArray();for(String name:names){if(candidates.length()<20)candidates.put(name);}
        return new JSONObject().put("id",id).put("kind","network_bucket").put("start",start/1000.0).put("end",end/1000.0).put("sampled_at",now/1000.0)
            .put("app",names.length==1?names[0]:"").put("label",label).put("source","android_networkstats")
            .put("rx_bytes",rx).put("tx_bytes",tx).put("network_scope","uid").put("network_type",network).put("resolution_seconds",(end-start)/1000.0)
            .put("data",new JSONObject().put("subject_key",subject).put("uid",uid).put("network_state","available").put("app_candidates",candidates));
    }
}
