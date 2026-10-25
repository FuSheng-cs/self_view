package top.tiantaishiju.selfview;

import android.content.*;
import android.database.DatabaseErrorHandler;
import android.database.sqlite.SQLiteDatabase;
import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;
import org.json.*;
import org.junit.*;
import org.junit.runner.RunWith;
import java.io.*;
import java.util.UUID;
import static org.junit.Assert.*;

@RunWith(AndroidJUnit4.class)
public class SyncReliabilityTest {
    private Context isolated;private Store store;private String prefix;
    @Before public void prepare()throws Exception{
        Context base=InstrumentationRegistry.getInstrumentation().getTargetContext();prefix="reliability_"+UUID.randomUUID().toString().replace("-","")+"_";
        isolated=new ContextWrapper(base){
            @Override public Context getApplicationContext(){return this;}
            @Override public SharedPreferences getSharedPreferences(String name,int mode){return base.getSharedPreferences(prefix+name,mode);}
            @Override public File getDatabasePath(String name){return base.getDatabasePath(prefix+name);}
            @Override public SQLiteDatabase openOrCreateDatabase(String name,int mode,SQLiteDatabase.CursorFactory factory){return base.openOrCreateDatabase(prefix+name,mode,factory);}
            @Override public SQLiteDatabase openOrCreateDatabase(String name,int mode,SQLiteDatabase.CursorFactory factory,DatabaseErrorHandler error){return base.openOrCreateDatabase(prefix+name,mode,factory,error);}
        };
        store=new Store(isolated);store.saveToken("instrumentation-only");store.prefs.edit().putString("url","http://127.0.0.1:47867").commit();
    }
    @After public void finish(){if(store!=null)store.close();Context base=InstrumentationRegistry.getInstrumentation().getTargetContext();base.deleteDatabase(prefix+"selfview.db");base.deleteSharedPreferences(prefix+"selfview");}
    private JSONObject event(String id)throws Exception{return new JSONObject().put("id",id).put("ts",(System.currentTimeMillis()-60000)/1000.0).put("app","test.app").put("label","test").put("kind","resume").put("instance","one");}
    private JSONObject position(String id,double ts)throws Exception{return new JSONObject().put("id",id).put("ts",ts).put("lat",36.18).put("lon",117.06).put("accuracy",25);}
    private JSONObject ack(JSONObject body)throws Exception{return new JSONObject().put("ok",true).put("batch_id",body.getString("id"));}

    @Test public void lostAckAndProcessReopenKeepFrozenBatchAndNewRows()throws Exception{
        store.put("events",event("first"));final String[] sent={null};
        try{store.upload((url,body,token)->{sent[0]=body.toString();throw new IOException("response lost");});fail("must retain unconfirmed batch");}catch(IOException expected){}
        assertTrue(store.hasPending());store.close();store=new Store(isolated);store.put("events",event("later"));
        store.upload((url,body,token)->{assertEquals(sent[0],body.toString());return ack(body);});
        assertEquals(1,store.count());assertFalse(store.hasPending());
        store.upload((url,body,token)->{assertEquals("later",body.getJSONArray("events").getJSONObject(0).getString("id"));return ack(body);});assertEquals(0,store.count());
    }
    @Test public void wrongBatchAckDoesNotClearDataOrAdvanceUploadTime()throws Exception{
        store.put("events",event("keep"));
        try{store.upload((url,body,token)->new JSONObject().put("ok",true).put("batch_id","wrong"));fail("must reject wrong ack");}catch(IOException expected){}
        assertEquals(1,store.count());assertTrue(store.hasPending());assertEquals(0,store.prefs.getLong("uploaded",0));
    }
    @Test public void server500ThenRetryUsesSameBatch()throws Exception{
        store.put("events",event("keep"));final String[] id={null};
        try{store.upload((url,body,token)->{id[0]=body.getString("id");throw new Store.HttpFailure(503,"2");});fail("must retry later");}catch(Store.HttpFailure expected){assertFalse(expected.permanent());assertEquals(2000,expected.retryDelay);}
        store.upload((url,body,token)->{assertEquals(id[0],body.getString("id"));return ack(body);});assertEquals(0,store.count());
    }
    @Test public void localPositionProgressCannotOvertake1000EventBatch()throws Exception{
        double ts=(System.currentTimeMillis()-1000)/1000.0;SQLiteDatabase db=store.getWritableDatabase();db.beginTransaction();try{for(int i=0;i<1000;i++)store.put("events",event("event"+i));store.put("positions",position("position",ts));db.setTransactionSuccessful();}finally{db.endTransaction();}
        store.prefs.edit().putLong("location_until",(long)(ts*1000)).commit();
        store.upload((url,body,token)->{assertEquals(1000,body.getJSONArray("events").length());assertEquals(0,body.getJSONArray("positions").length());assertEquals(0,body.getJSONObject("status").getDouble("location_collected_until"),.001);assertEquals(ts,body.getJSONObject("status").getDouble("location_observed_until"),.002);return ack(body);});
        assertEquals(1,store.count());store.upload((url,body,token)->{assertEquals(ts,body.getJSONObject("status").getDouble("location_collected_until"),.002);return ack(body);});assertEquals(0,store.count());
    }
    @Test public void incompletePauseIsFinishedBeforeResume()throws Exception{
        store.prefs.edit().putBoolean("enabled",true).putLong("usage_until",System.currentTimeMillis()-1000).commit();long pause=UsageWorker.requestPause(isolated);
        assertFalse(store.prefs.getBoolean("enabled",true));assertEquals(pause,store.prefs.getLong("pause_pending_at",0));store.close();store=new Store(isolated);
        UsageWorker.resume(isolated);assertTrue(store.prefs.getBoolean("enabled",false));assertEquals(0,store.prefs.getLong("pause_pending_at",-1));assertTrue(store.prefs.getLong("usage_floor",0)>=pause);
        try(android.database.Cursor c=store.getReadableDatabase().rawQuery("SELECT payload FROM outbox WHERE kind='events'",null)){boolean found=false;while(c.moveToNext())if(new JSONObject(c.getString(0)).optString("kind").equals("lock"))found=true;assertTrue(found);}
    }
    @Test public void malformedRepairResponseCannotPartiallyReplaceConnection()throws Exception{
        store.prefs.edit().putString("device_id","original").putString("name","old").commit();
        try{store.saveConnection("https://example.invalid",new JSONObject().put("token","new-token"));fail("missing identity must reject");}catch(JSONException expected){}
        assertEquals("instrumentation-only",store.token());assertEquals("original",store.prefs.getString("device_id",""));assertEquals("http://127.0.0.1:47867",store.prefs.getString("url",""));
    }
    @Test public void repeatedPauseKeepsOriginalDurableBoundary(){
        long boundary=System.currentTimeMillis()-30000;
        store.prefs.edit().putBoolean("enabled",false).putBoolean("was_paused",true).putLong("pause_pending_at",boundary).commit();
        assertEquals(boundary,UsageWorker.requestPause(isolated));
        assertEquals(boundary,store.prefs.getLong("pause_pending_at",0));
    }
    private JSONObject pairedResponse(String identity,String platform)throws Exception{
        return new JSONObject().put("device_id",identity).put("platform",platform).put("token","new-instrumentation-only").put("name","test");
    }
    @Test public void repairBindsOriginalIdentityBeforeTheCodeIsConsumed()throws Exception{
        store.prefs.edit().putString("device_id","original").commit();store.put("events",event("offline"));
        store.pair("http://127.0.0.1:47867","one-time-test-code",(url,body,token)->{
            assertEquals("original",body.getString("expected_device_id"));assertEquals("android",body.getString("expected_platform"));
            assertNull(token);return pairedResponse("original","android");
        });
        assertEquals(1,store.count());assertEquals("original",store.prefs.getString("device_id",""));
    }
    @Test public void backlogCannotMoveServersOrReplaceIdentityAfterAnInvalidResponse()throws Exception{
        store.prefs.edit().putString("device_id","original").commit();store.put("events",event("offline"));
        try{store.pair("https://other.example","test-code",(u,b,t)->{fail("must not send");return null;});fail("different server must reject");}catch(IOException expected){}
        try{store.pair("http://127.0.0.1:47867","test-code",(u,b,t)->pairedResponse("wrong","android"));fail("wrong identity must reject");}catch(IOException expected){}
        assertEquals("instrumentation-only",store.token());assertEquals("original",store.prefs.getString("device_id",""));assertEquals(1,store.count());
    }
    @Test public void wrongPlatformResponseCannotReplaceTheConnection()throws Exception{
        try{store.pair("http://127.0.0.1:47867","test-code",(u,b,t)->pairedResponse("new","windows"));fail("wrong platform must reject");}catch(IOException expected){}
        assertEquals("instrumentation-only",store.token());
    }
    @Test public void emptyQueueEnrollmentStillRequiresAnAndroidPairCode()throws Exception{
        store.pair("http://127.0.0.1:47867","test-code",(u,b,t)->{
            assertEquals("android",b.getString("expected_platform"));assertFalse(b.has("expected_device_id"));return pairedResponse("new","android");
        });assertEquals("new",store.prefs.getString("device_id",""));
    }
    @Test public void actualNetworkReaderHandlesSystemPermissionWithoutBlockingOtherRecords()throws Exception{
        store.prefs.edit().putBoolean("enabled",true).commit();
        NetworkCollector.collect(isolated);
        String state=store.prefs.getString("network_collection_state","");
        if(!UsageWorker.allowed(isolated))assertEquals("permission_denied",state);
        else assertTrue("Unexpected system network state: "+state,java.util.Arrays.asList("available","partial","no_buckets").contains(state));
        store.put("events",event("still-records"));assertTrue(store.count()>0);
    }
    @Test public void pairingKeepsSpacePathAndSpaceName()throws Exception{
        store.pair("https://example.test/s/partner","test-code",(address,body,token)->{
            assertEquals("https://example.test/s/partner/api/v1/enroll",address);
            return pairedResponse("partner-phone","android").put("space_name","她的空间");
        });
        assertEquals("https://example.test/s/partner",store.prefs.getString("url",""));
        assertEquals("她的空间",store.prefs.getString("space_name",""));
    }
    @Test public void realPrefixedServerAcceptsAllTelemetryAndConfirmsTheQueue()throws Exception{
        android.os.Bundle arguments=InstrumentationRegistry.getArguments();
        org.junit.Assume.assumeTrue(arguments.containsKey("space_pair_code"));
        store.pair(arguments.getString("space_pair_server"),arguments.getString("space_pair_code"));
        assertEquals("她的空间",store.prefs.getString("space_name",""));
        long now=System.currentTimeMillis();
        store.prefs.edit().putLong("usage_until",now).putBoolean("enabled",true).putString("network_collection_state","available").putLong("network_collected_at",now).commit();
        store.put("events",event("scoped-event"));
        store.put("positions",position("scoped-position-a",(now-360000)/1000.0));
        store.put("positions",position("scoped-position-b",(now-60000)/1000.0));
        store.putNetwork(NetworkCollector.window(android.net.ConnectivityManager.TYPE_WIFI,10101,now-3600000,now-60000,1000,100,now,new String[]{"test.app"},"Test app"),now);
        store.upload();
        assertEquals(0,store.count());assertFalse(store.hasPending());
        assertTrue(store.prefs.getLong("uploaded",0)>0);
    }
}
