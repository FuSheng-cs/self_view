package top.tiantaishiju.selfview;

import android.app.*;
import android.content.*;
import android.hardware.*;
import android.location.Location;
import android.location.LocationManager;
import android.net.*;
import android.os.*;
import com.google.android.gms.common.ConnectionResult;
import com.google.android.gms.common.GoogleApiAvailability;
import com.google.android.gms.location.*;
import com.google.android.gms.tasks.CancellationTokenSource;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Low-power continuous sources, with bounded recovery when real samples go stale. */
public class LocationService extends Service {
    public static volatile boolean running=false;
    private Store store;
    private FusedLocationProviderClient fused;
    private LocationManager platform;
    private SensorManager sensors;
    private Sensor motion;
    private Handler handler;
    private ConnectivityManager connectivity;
    private volatile boolean moving=false;
    private boolean initialized=false,lastFine=false,systemSuspended=false,sourceResetNeeded=true;
    private boolean nativeRegistered=false,gpsActive=false,currentInFlight=false;
    private boolean receiverRegistered=false,networkRegistered=false;
    private volatile boolean destroyed=false,syncQueued=false;
    private long lastMotion=0,startedAt=0;
    private int subscriptionGeneration=0,currentGeneration=0;
    private Location last;
    private CancellationTokenSource currentRequest;
    private final ExecutorService io=Executors.newSingleThreadExecutor();
    // A slow HTTP response must not hold up durable position writes.
    private final ExecutorService uploader=Executors.newSingleThreadExecutor();

    private final LocationCallback callback=new LocationCallback(){
        @Override public void onLocationResult(LocationResult result){
            for(Location p:result.getLocations())save(p,"gms-fused",false);
        }
        @Override public void onLocationAvailability(LocationAvailability availability){
            if(destroyed)return;
            store.prefs.edit().putBoolean("location_gms_available",availability.isLocationAvailable()).apply();
            if(!availability.isLocationAvailable())maintenance();
        }
    };
    private final android.location.LocationListener nativeListener=new android.location.LocationListener(){
        @Override public void onLocationChanged(Location p){save(p,"android-"+p.getProvider(),false);}
        @Override public void onProviderEnabled(String provider){sourceResetNeeded=true;maintenance();}
        @Override public void onProviderDisabled(String provider){sourceResetNeeded=true;maintenance();}
        @Override public void onStatusChanged(String provider,int status,Bundle extras){}
    };
    private final android.location.LocationListener gpsListener=new android.location.LocationListener(){
        @Override public void onLocationChanged(Location p){save(p,"android-gps-recovery",false);if(LocationPolicy.valid(p,System.currentTimeMillis(),store.prefs.getLong("recording_started_at",0))&&p.getAccuracy()<=30&&System.currentTimeMillis()-p.getTime()<=60_000)stopGps();}
        @Override public void onProviderEnabled(String provider){}
        @Override public void onProviderDisabled(String provider){stopGps();}
        @Override public void onStatusChanged(String provider,int status,Bundle extras){}
    };
    private final TriggerEventListener trigger=new TriggerEventListener(){
        @Override public void onTrigger(TriggerEvent event){
            if(destroyed)return;lastMotion=SystemClock.elapsedRealtime();setMoving(true);armMotion();
        }
    };
    private final ConnectivityManager.NetworkCallback networkCallback=new ConnectivityManager.NetworkCallback(){
        @Override public void onAvailable(Network network){handler.post(()->{if(!destroyed){maintenance();maybeUpload("network_available");}});}
    };
    private final BroadcastReceiver providers=new BroadcastReceiver(){
        @Override public void onReceive(Context context,Intent intent){
            if(destroyed)return;
            // Re-register only on a provider change; normal worker heartbeats do not reset requests.
            sourceResetNeeded=true;maintenance();
        }
    };
    private final Runnable timer=new Runnable(){
        @Override public void run(){
            if(destroyed)return;maintenance();
            if(!destroyed)handler.postDelayed(this,LocationPolicy.CHECK_INTERVAL);
        }
    };
    private final Runnable gpsTimeout=()->stopGps();

    @Override public void onCreate(){
        super.onCreate();store=new Store(this);handler=new Handler(Looper.getMainLooper());
        platform=(LocationManager)getSystemService(LOCATION_SERVICE);
        sensors=(SensorManager)getSystemService(SENSOR_SERVICE);
        if(sensors!=null)motion=sensors.getDefaultSensor(Sensor.TYPE_SIGNIFICANT_MOTION);
        startedAt=System.currentTimeMillis();initGms();
    }
    private void initGms(){
        if(fused!=null)return;
        try{
            if(GoogleApiAvailability.getInstance().isGooglePlayServicesAvailable(this)==ConnectionResult.SUCCESS){
                fused=LocationServices.getFusedLocationProviderClient(this);
                store.prefs.edit().putString("location_gms_error","").apply();
            }else store.prefs.edit().putString("location_gms_error","Google 定位不可用，使用系统定位").apply();
        }catch(Exception error){store.prefs.edit().putString("location_gms_error","Google 定位不可用，使用系统定位").apply();}
    }
    @Override public int onStartCommand(Intent intent,int flags,int startId){
        if(intent!=null&&"pause".equals(intent.getAction())){
            long until=UsageWorker.requestPause(this);
            io.execute(()->{try{UsageWorker.finishPause(this,until);}catch(Exception ignored){}UploadWorker.now(this,"pause_flush");});
            stopSelf();return START_NOT_STICKY;
        }
        if(!allowed()){stopSelf();return START_NOT_STICKY;}
        try{
            NotificationManager nm=(NotificationManager)getSystemService(NOTIFICATION_SERVICE);
            nm.createNotificationChannel(new NotificationChannel("recording","记录状态",NotificationManager.IMPORTANCE_LOW));
            startForeground(41,notification());running=true;
            if(!initialized){
                initialized=true;
                IntentFilter filter=new IntentFilter(LocationManager.PROVIDERS_CHANGED_ACTION);
                if(Build.VERSION.SDK_INT>=33)registerReceiver(providers,filter,Context.RECEIVER_NOT_EXPORTED);else registerReceiver(providers,filter);
                receiverRegistered=true;
                connectivity=(ConnectivityManager)getSystemService(CONNECTIVITY_SERVICE);
                try{connectivity.registerDefaultNetworkCallback(networkCallback);networkRegistered=true;}catch(Exception ignored){}
                requestSources();armMotion();fresh(false);handler.postDelayed(timer,LocationPolicy.CHECK_INTERVAL);
            }
            if(intent!=null&&"sample".equals(intent.getAction()))fresh(true);
            maintenance();maybeUpload("service_recovery");return START_STICKY;
        }catch(Exception error){
            store.prefs.edit().putString("location_state","后台定位未启动，请检查系统权限；应用记录继续").apply();
            stopSelf();return START_NOT_STICKY;
        }
    }
    private boolean allowed(){
        if(destroyed)return false;
        if(!store.prefs.getBoolean("enabled",false))return false;
        if(!RecorderState.locationAllowed(this)){
            store.prefs.edit().putString("location_state","定位权限已撤回；应用记录继续").apply();return false;
        }
        return true;
    }
    private boolean providerOn(){return RecorderState.locationOn(this);}
    private boolean enabledProvider(String name){
        try{return platform!=null&&platform.getAllProviders().contains(name)&&platform.isProviderEnabled(name);}catch(Exception error){return false;}
    }
    private String mode(){
        return (RecorderState.fine(this)?"":"大致位置 · ")+(moving?"移动采样，目标约1分钟":"省电采样，目标约5分钟");
    }
    private long age(){return LocationPolicy.sampleAge(store.prefs.getLong("location_until",0),store.prefs.getLong("recording_started_at",startedAt),System.currentTimeMillis());}
    private void maintenance(){
        if(destroyed)return;
        if(!allowed()){stopSelf();return;}
        long now=System.currentTimeMillis();
        if(gpsActive&&now>=store.prefs.getLong("location_gps_until",0))stopGps();
        store.prefs.edit().putLong("service_seen_at",now).apply();
        if(!providerOn()){
            if(!systemSuspended){stopSources();systemSuspended=true;}
            store.prefs.edit().putString("location_state","系统定位已关闭，开启后自动恢复；应用记录继续").apply();
            maybeUpload("foreground_watchdog");return;
        }
        if(systemSuspended||sourceResetNeeded||lastFine!=RecorderState.fine(this)){
            systemSuspended=false;requestSources();fresh(false);
        }
        if(moving&&SystemClock.elapsedRealtime()-lastMotion>10*60_000L)setMoving(false);
        long sampleAge=age();
        if(LocationPolicy.recoveryDue(sampleAge,moving,now,store.prefs.getLong("location_last_recovery_at",0))){
            store.prefs.edit().putLong("location_last_recovery_at",now)
                .putInt("location_recovery_count",store.prefs.getInt("location_recovery_count",0)+1).apply();
            if(fused!=null)try{fused.flushLocations();}catch(Exception ignored){}
            requestSources();fresh(false);
        }
        if(LocationPolicy.gpsDue(sampleAge,store.prefs.getFloat("location_accuracy",0),moving,RecorderState.fine(this),now,store.prefs.getLong("location_last_gps_at",0)))startGps(false);
        if(sampleAge>=LocationPolicy.staleAfter(moving))store.prefs.edit().putString("location_state","位置采样延迟，正在自动恢复；已有记录保留").apply();
        else if(store.prefs.getLong("location_until",0)>0)store.prefs.edit().putString("location_state",mode()).apply();
        maybeUpload("foreground_watchdog");
    }
    private void requestSources(){
        if(!allowed()||!providerOn())return;
        sourceResetNeeded=false;
        lastFine=RecorderState.fine(this);initGms();
        long interval=LocationPolicy.interval(moving),now=System.currentTimeMillis();
        store.prefs.edit().putLong("location_requested_at",now).putLong("location_interval_ms",interval)
            .putBoolean("location_moving",moving).apply();
        try{
            platform.removeUpdates(nativeListener);int count=0;
            for(String name:new String[]{LocationManager.NETWORK_PROVIDER,LocationManager.PASSIVE_PROVIDER}){
                if(!enabledProvider(name))continue;
                // Passive listening never initiates another app's expensive fix.
                platform.requestLocationUpdates(name,LocationManager.PASSIVE_PROVIDER.equals(name)?30_000:interval,0,nativeListener,Looper.getMainLooper());count++;
            }
            nativeRegistered=count>0;
            store.prefs.edit().putString("location_native_error",count>0?"":"没有可用的系统网络／被动定位源").apply();
        }catch(SecurityException error){nativeRegistered=false;store.prefs.edit().putString("location_native_error","定位权限已变化，等待授权恢复").apply();}
        catch(Exception error){nativeRegistered=false;store.prefs.edit().putString("location_native_error","系统定位订阅未完成，将自动重试").apply();}
        store.prefs.edit().putString("location_backend",fused==null?"Android 系统定位":"GMS + Android 系统定位").apply();
        if(fused==null)return;
        final int generation=++subscriptionGeneration;
        try{
            fused.removeLocationUpdates(callback).addOnCompleteListener(ignored->{
                if(destroyed||generation!=subscriptionGeneration||!allowed()||!providerOn())return;
                try{
                    LocationRequest req=new LocationRequest.Builder(Priority.PRIORITY_BALANCED_POWER_ACCURACY,interval)
                        .setGranularity(Granularity.GRANULARITY_PERMISSION_LEVEL)
                        .setMinUpdateIntervalMillis(moving?30_000:120_000).setMaxUpdateDelayMillis(interval).build();
                    fused.requestLocationUpdates(req,callback,Looper.getMainLooper())
                        .addOnFailureListener(error->{if(!destroyed)store.prefs.edit().putString("location_gms_error","Google 定位订阅失败，系统定位继续").apply();});
                }catch(SecurityException error){if(!destroyed)store.prefs.edit().putString("location_gms_error","定位权限已变化，等待授权恢复").apply();}
                catch(Exception error){if(!destroyed)store.prefs.edit().putString("location_gms_error","Google 定位订阅失败，系统定位继续").apply();}
            });
        }catch(Exception error){store.prefs.edit().putString("location_gms_error","Google 定位暂不可用，系统定位继续").apply();}
    }
    private void fresh(boolean manual){
        if(!allowed()||!providerOn())return;
        // Only genuinely recent cache entries are useful as a warm start; never retimestamp them.
        for(String name:new String[]{LocationManager.NETWORK_PROVIDER,LocationManager.GPS_PROVIDER})try{
            Location cached=platform.getLastKnownLocation(name);
            if(cached!=null&&System.currentTimeMillis()-cached.getTime()<=120_000)save(cached,"android-"+name+"-cached",false);
        }catch(SecurityException ignored){return;}catch(Exception ignored){}
        if(manual)startGps(true);
        if(fused==null||currentInFlight)return;
        currentInFlight=true;currentRequest=new CancellationTokenSource();final int generation=++currentGeneration;
        try{
            CurrentLocationRequest request=new CurrentLocationRequest.Builder()
                .setPriority(manual&&RecorderState.fine(this)?Priority.PRIORITY_HIGH_ACCURACY:Priority.PRIORITY_BALANCED_POWER_ACCURACY)
                .setGranularity(Granularity.GRANULARITY_PERMISSION_LEVEL).setMaxUpdateAgeMillis(0).setDurationMillis(15_000).build();
            fused.getCurrentLocation(request,currentRequest.getToken()).addOnSuccessListener(p->{
                if(generation!=currentGeneration)return;currentInFlight=false;if(destroyed)return;
                if(p!=null)save(p,"gms-fused",true);
                else store.prefs.edit().putString("location_gms_error","Google 本次未返回新位置，系统采样与自动恢复继续").apply();
            }).addOnFailureListener(error->{if(generation!=currentGeneration)return;currentInFlight=false;if(!destroyed)store.prefs.edit().putString("location_gms_error","Google 本次定位失败，系统采样继续").apply();})
                .addOnCanceledListener(()->{if(generation==currentGeneration)currentInFlight=false;});
        }catch(SecurityException error){currentInFlight=false;store.prefs.edit().putString("location_gms_error","定位权限已变化，等待授权恢复").apply();}
        catch(Exception error){currentInFlight=false;store.prefs.edit().putString("location_gms_error","Google 当前定位未启动，系统采样继续").apply();}
    }
    private void startGps(boolean manual){
        if(gpsActive||!allowed()||!providerOn()||!RecorderState.fine(this)||!enabledProvider(LocationManager.GPS_PROVIDER))return;
        try{
            if(Build.VERSION.SDK_INT>=31){
                android.location.LocationRequest request=new android.location.LocationRequest.Builder(5_000)
                    .setQuality(android.location.LocationRequest.QUALITY_HIGH_ACCURACY)
                    .setDurationMillis(LocationPolicy.GPS_DURATION).setMaxUpdates(6).build();
                platform.requestLocationUpdates(LocationManager.GPS_PROVIDER,request,getMainExecutor(),gpsListener);
            }else platform.requestLocationUpdates(LocationManager.GPS_PROVIDER,5_000,0,gpsListener,Looper.getMainLooper());
            gpsActive=true;long now=System.currentTimeMillis();
            store.prefs.edit().putLong("location_last_gps_at",now).putLong("location_gps_until",now+LocationPolicy.GPS_DURATION).apply();
            handler.removeCallbacks(gpsTimeout);handler.postDelayed(gpsTimeout,LocationPolicy.GPS_DURATION);
        }catch(SecurityException error){store.prefs.edit().putString("location_native_error","精确定位权限已变化，等待授权恢复").apply();}
        catch(Exception error){store.prefs.edit().putString("location_native_error","本次短时 GPS 未启动，低功耗采样继续").apply();}
    }
    private void stopGps(){
        if(handler!=null)handler.removeCallbacks(gpsTimeout);
        try{if(platform!=null)platform.removeUpdates(gpsListener);}catch(Exception ignored){}
        gpsActive=false;
        if(store!=null&&!destroyed)store.prefs.edit().putLong("location_gps_until",0).apply();
    }
    private void save(Location p,String source,boolean uploadNow){
        if(destroyed||!allowed()||!providerOn())return;
        long now=System.currentTimeMillis();
        store.prefs.edit().putLong("location_last_callback_at",now).apply();
        if(!LocationPolicy.valid(p,now,store.prefs.getLong("recording_started_at",0)))return;
        if(last==null||p.getTime()>last.getTime()){
            if((p.hasSpeed()&&Float.isFinite(p.getSpeed())&&p.getSpeed()>=0.8&&p.getAccuracy()<100)
                ||(last!=null&&p.getAccuracy()<150&&last.getAccuracy()<150&&p.distanceTo(last)>Math.max(50,p.getAccuracy()+last.getAccuracy()))){
                lastMotion=SystemClock.elapsedRealtime();setMoving(true);
            }
            last=new Location(p);
        }
        Location copy=new Location(p);
        io.execute(()->{
            try{
                if(destroyed||!RecorderState.locationAllowed(this)||!providerOn())return;
                if(!LocationRecorder.persist(store,copy,source,System.currentTimeMillis()))return;
                if(copy.getTime()>=store.prefs.getLong("location_until",0))store.prefs.edit().putString("location_state",mode()).commit();
                if(uploadNow)UploadWorker.now(this,"location_sample");
                handler.post(()->maybeUpload("location_due"));
            }catch(Exception error){store.prefs.edit().putString("location_save_error","位置未保存，请检查本机存储")
                .putString("location_state","位置暂未保存，将继续尝试；请检查本机存储").apply();}
        });
    }
    private void maybeUpload(String reason){
        if(destroyed||syncQueued||!store.paired()||!RecorderState.network(this)||!store.prefs.getString("sync_blocked","").isEmpty())return;
        long now=System.currentTimeMillis();
        boolean due=LocationPolicy.uploadDue(now,store.prefs.getLong("uploaded",0),store.prefs.getLong("retry_not_before",0),
            store.count()>0,store.hasPending(),SyncEngine.due(this),"network_available".equals(reason));
        if(!due)return;syncQueued=true;
        uploader.execute(()->{try{SyncEngine.run(this,reason,()->destroyed);}finally{syncQueued=false;}});
    }
    private Notification notification(){
        PendingIntent open=PendingIntent.getActivity(this,0,new Intent(this,MainActivity.class),PendingIntent.FLAG_IMMUTABLE|PendingIntent.FLAG_UPDATE_CURRENT);
        PendingIntent pause=PendingIntent.getService(this,1,new Intent(this,LocationService.class).setAction("pause"),PendingIntent.FLAG_IMMUTABLE|PendingIntent.FLAG_UPDATE_CURRENT);
        return new Notification.Builder(this,"recording").setContentTitle("Self View 正在记录")
            .setContentText((moving?"移动采样":"省电采样")+" · 后台自动同步").setSmallIcon(R.drawable.ic_selfview)
            .setContentIntent(open).setOngoing(true).addAction(new Notification.Action.Builder(null,"暂停记录",pause).build()).build();
    }
    private void armMotion(){try{if(motion!=null&&!destroyed)sensors.requestTriggerSensor(trigger,motion);}catch(Exception ignored){}}
    private void setMoving(boolean value){
        if(moving==value)return;moving=value;requestSources();
        try{((NotificationManager)getSystemService(NOTIFICATION_SERVICE)).notify(41,notification());}catch(Exception ignored){}
    }
    private void stopSources(){
        ++subscriptionGeneration;++currentGeneration;
        if(currentRequest!=null)currentRequest.cancel();currentInFlight=false;
        try{if(fused!=null)fused.removeLocationUpdates(callback);}catch(Exception ignored){}
        try{if(platform!=null)platform.removeUpdates(nativeListener);}catch(Exception ignored){}
        nativeRegistered=false;stopGps();
    }
    @Override public void onTaskRemoved(Intent root){if(store.prefs.getBoolean("enabled",false))UploadWorker.now(this,"task_removed");super.onTaskRemoved(root);}
    @Override public void onDestroy(){
        running=false;destroyed=true;stopSources();handler.removeCallbacksAndMessages(null);
        try{if(motion!=null)sensors.cancelTriggerSensor(trigger,motion);}catch(Exception ignored){}
        try{if(receiverRegistered)unregisterReceiver(providers);}catch(Exception ignored){}
        try{if(networkRegistered)connectivity.unregisterNetworkCallback(networkCallback);}catch(Exception ignored){}
        io.execute(()->store.close());io.shutdown();uploader.shutdown();super.onDestroy();
    }
    @Override public IBinder onBind(Intent intent){return null;}
}
