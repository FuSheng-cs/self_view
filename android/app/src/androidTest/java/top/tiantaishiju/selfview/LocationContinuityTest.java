package top.tiantaishiju.selfview;

import android.content.*;
import android.database.DatabaseErrorHandler;
import android.database.sqlite.*;
import android.location.Location;
import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;
import org.junit.*;
import org.junit.runner.RunWith;
import java.io.File;
import java.util.UUID;
import static org.junit.Assert.*;

@RunWith(AndroidJUnit4.class)
public class LocationContinuityTest {
    private Context isolated,base;private String prefix;private Store store;private long now;
    @Before public void setup(){
        base=InstrumentationRegistry.getInstrumentation().getTargetContext();prefix="location_test_"+UUID.randomUUID().toString().replace("-","")+"_";
        isolated=new ContextWrapper(base){
            @Override public Context getApplicationContext(){return this;}
            @Override public SharedPreferences getSharedPreferences(String name,int mode){return base.getSharedPreferences(prefix+name,mode);}
            @Override public File getDatabasePath(String name){return base.getDatabasePath(prefix+name);}
            @Override public SQLiteDatabase openOrCreateDatabase(String name,int mode,SQLiteDatabase.CursorFactory f){return base.openOrCreateDatabase(prefix+name,mode,f);}
            @Override public SQLiteDatabase openOrCreateDatabase(String name,int mode,SQLiteDatabase.CursorFactory f,DatabaseErrorHandler e){return base.openOrCreateDatabase(prefix+name,mode,f,e);}
        };
        store=new Store(isolated);now=System.currentTimeMillis();store.prefs.edit().putBoolean("enabled",true).putLong("recording_started_at",now-LocationPolicy.MAX_HISTORY_AGE).commit();
    }
    @After public void cleanup(){store.close();base.deleteDatabase(prefix+"selfview.db");base.deleteSharedPreferences(prefix+"selfview");}
    private Location point(long ts,double lon,float accuracy){Location p=new Location("test");p.setTime(ts);p.setElapsedRealtimeNanos(android.os.SystemClock.elapsedRealtimeNanos());p.setLatitude(36.18);p.setLongitude(lon);p.setAccuracy(accuracy);return p;}
    @Test public void lateBatchPreservesBothPointsWithoutRegressingProgress()throws Exception{
        assertTrue(LocationRecorder.persist(store,point(now-60_000,117.06,20),"gms-fused",now));
        assertTrue(LocationRecorder.persist(store,point(now-20*60_000,117.061,30),"gms-fused",now));
        assertEquals(2,store.count());assertEquals(now-60_000,store.prefs.getLong("location_until",0));
        assertEquals(20f,store.prefs.getFloat("location_accuracy",0),.001);
    }
    @Test public void sourceDuplicateUsesTheExistingStableIdentity()throws Exception{
        Location p=point(now-1000,117.06,25);
        LocationRecorder.persist(store,p,"gms-fused",now);LocationRecorder.persist(store,p,"android-network",now);
        assertEquals(1,store.count());
    }
    @Test public void repeatedCachedPointsCannotMakeProgressAppearCurrent()throws Exception{
        Location p=point(now-20*60_000,117.06,15);
        LocationRecorder.persist(store,p,"android-gps-cached",now);
        LocationRecorder.persist(store,p,"android-gps-cached",now+60_000);
        assertEquals(now-20*60_000,store.prefs.getLong("location_until",0));
        assertTrue(LocationPolicy.recoveryDue(LocationPolicy.sampleAge(p.getTime(),now-60*60_000,now),false,now,0));
    }
    @Test public void samplesBeforePauseResumeBoundaryAreNotReintroduced()throws Exception{
        store.prefs.edit().putLong("recording_started_at",now).commit();
        assertFalse(LocationRecorder.persist(store,point(now-1,117.06,15),"gms-fused",now));
        assertEquals(0,store.count());
        assertTrue(LocationRecorder.persist(store,point(now,117.06,15),"android-network",now));
    }
    @Test public void aCallbackAfterPauseCannotWriteNewRecords()throws Exception{
        UsageWorker.requestPause(isolated);
        assertFalse(LocationRecorder.persist(store,point(now,117.06,15),"android-network",now));
        assertEquals(0,store.count());
    }
    @Test public void invalidCoordinatesAccuracyAndClockAreRejected(){
        Location p=point(now,117.06,15);p.setLatitude(Double.NaN);assertFalse(LocationPolicy.valid(p,now,0));
        p=point(now,117.06,Float.NaN);assertFalse(LocationPolicy.valid(p,now,0));
        p=point(now+120_000,117.06,15);assertFalse(LocationPolicy.valid(p,now,0));
        p=point(now-LocationPolicy.MAX_HISTORY_AGE-1,117.06,15);assertFalse(LocationPolicy.valid(p,now,0));
    }
    @Test public void nativeLocationsPersistWithTheirRealSourceAndTimestamp()throws Exception{
        Location p=point(now-3000,117.06,12);
        LocationRecorder.persist(store,p,"android-gps-recovery",now);
        try(android.database.Cursor c=store.getReadableDatabase().rawQuery("SELECT payload FROM outbox",null)){
            assertTrue(c.moveToFirst());org.json.JSONObject item=new org.json.JSONObject(c.getString(0));
            assertEquals("android-gps-recovery",item.getString("provider"));assertEquals(p.getTime()/1000.0,item.getDouble("ts"),.0001);
        }
    }
    @Test public void storageFailureDoesNotAdvanceSampleProgress()throws Exception{
        Store broken=new Store(isolated){@Override public void put(String kind,org.json.JSONObject object){throw new SQLiteFullException("Injected storage failure");}};
        try{
            try{LocationRecorder.persist(broken,point(now,117.06,10),"android-network",now);fail("storage failure must propagate");}catch(SQLiteFullException expected){}
            assertEquals(0,store.prefs.getLong("location_until",0));assertEquals(0,store.prefs.getLong("location_last_saved_at",0));
        }finally{broken.close();}
    }
    @Test public void lateHistoryCanBeOlderThanTheOldThirtyMinuteCutoff()throws Exception{
        assertTrue(LocationRecorder.persist(store,point(now-2*60*60_000,117.06,30),"gms-fused",now));
        assertEquals(1,store.count());
    }
    @Test public void healthySubscriptionDoesNotSuppressMissingSampleRecovery(){
        assertTrue(LocationPolicy.recoveryDue(8*60_000,false,now,0));
        assertFalse(LocationPolicy.recoveryDue(8*60_000,false,now,now-60_000));
        assertTrue(LocationPolicy.recoveryDue(3*60_000,true,now,now-2*60_000));
        assertFalse(LocationPolicy.recoveryDue(60_000,true,now,0));
    }
    @Test public void twentyMinuteFailureCannotCauseContinuousGps(){
        long start=3_600_000,last=0;int bursts=0;
        for(int minute=0;minute<20;minute++)if(LocationPolicy.gpsDue(minute*60_000,100,false,true,start+minute*60_000,last)){bursts++;last=start+minute*60_000;}
        assertEquals(2,bursts);
        assertFalse(LocationPolicy.gpsDue(60*60_000,100,true,false,now,0));
    }
    @Test public void aNewRecordingPeriodGetsAFirstFixGracePeriod(){
        assertEquals(60_000,LocationPolicy.sampleAge(now-60*60_000,now-60_000,now));
        assertFalse(LocationPolicy.recoveryDue(60_000,false,now,0));
    }
    @Test public void clockCorrectionDoesNotFreezeRecoveryForever(){
        assertTrue(LocationPolicy.recoveryDue(10*60_000,false,now,now+60_000));
        assertTrue(LocationPolicy.gpsDue(10*60_000,100,false,true,now,now+60_000));
    }
    @Test public void failedUploadsRetryAfterBackoffInsteadOfWaitingForTheBatchInterval(){
        assertFalse(LocationPolicy.uploadDue(now,now-120_000,now+1000,true,true,false,true));
        assertTrue(LocationPolicy.uploadDue(now,now-120_000,now-1000,true,true,false,false));
        assertFalse(LocationPolicy.uploadDue(now,now-120_000,0,true,false,false,false));
    }
    @Test public void pendingStatusOnlyBatchesAlsoRetryWithoutAQueuedPosition(){
        assertTrue(LocationPolicy.uploadDue(now,now-60_000,now-1,false,true,false,false));
        assertFalse(LocationPolicy.uploadDue(now,now-60_000,now-1,false,false,false,false));
    }
    @Test public void healthyUploadsKeepBatchingAndReconnectFlushesOnlyWhenNeeded(){
        assertFalse(LocationPolicy.uploadDue(now,now-60_000,0,true,false,false,false));
        assertTrue(LocationPolicy.uploadDue(now,now-300_000,0,true,false,false,false));
        assertTrue(LocationPolicy.uploadDue(now,now-60_000,0,true,false,false,true));
        assertFalse(LocationPolicy.uploadDue(now,now-60_000,0,false,false,false,true));
        assertTrue(LocationPolicy.uploadDue(now,now+60_000,0,true,false,false,false));
    }
}
