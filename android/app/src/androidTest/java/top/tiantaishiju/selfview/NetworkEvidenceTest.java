package top.tiantaishiju.selfview;

import android.net.ConnectivityManager;
import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;
import org.json.*;
import org.junit.*;
import org.junit.runner.RunWith;
import java.io.IOException;
import java.util.UUID;
import static org.junit.Assert.*;

@RunWith(AndroidJUnit4.class)
public class NetworkEvidenceTest {
    private Store store;private String namespace;
    @Before public void before()throws Exception{
        namespace="network_test_"+UUID.randomUUID().toString().replace("-","");
        store=new Store(InstrumentationRegistry.getInstrumentation().getTargetContext(),namespace);
        store.saveToken("instrumentation-only");store.prefs.edit().putString("url","http://127.0.0.1:47867").commit();
    }
    @After public void after(){store.close();android.content.Context c=InstrumentationRegistry.getInstrumentation().getTargetContext();c.deleteDatabase(namespace+".db");c.deleteSharedPreferences(namespace);}
    private JSONObject row(long rx,long now)throws Exception{return NetworkCollector.window(ConnectivityManager.TYPE_WIFI,10101,1700000000000L,1700007200000L,rx,10,now,new String[]{"test.app"},"Test");}
    @Test public void preservesOriginalBucketAndSharedUidUncertainty()throws Exception{
        JSONObject r=NetworkCollector.window(ConnectivityManager.TYPE_MOBILE,10101,1700000000000L,1700007200000L,100,20,1700007300000L,new String[]{"b.app","a.app"},"");
        assertEquals(7200,r.getDouble("resolution_seconds"),0);assertEquals("",r.getString("app"));
        assertEquals(2,r.getJSONObject("data").getJSONArray("app_candidates").length());
        assertEquals("uid",r.getString("network_scope"));
    }
    @Test public void unchangedCountersDoNotRequeueAndChangedSnapshotSurvivesAck()throws Exception{
        long now=System.currentTimeMillis();assertTrue(store.putNetwork(row(100,now),now));
        assertFalse(store.putNetwork(row(100,now+1000),now+1000));assertEquals(1,store.count());
        try{store.upload((url,b,t)->{if(url.endsWith("capabilities"))return new JSONObject().put("observation_schema",1);throw new IOException("lost ack");});fail();}catch(IOException expected){}
        store.putNetwork(row(200,now+2000),now+2000);
        store.upload((url,b,t)->url.endsWith("capabilities")?new JSONObject().put("observation_schema",1):new JSONObject().put("ok",true).put("batch_id",b.getString("id")).put("observations",1));
        assertEquals(1,store.count());assertFalse(store.hasPending());
        store.upload((url,b,t)->{if(url.endsWith("capabilities"))return new JSONObject().put("observation_schema",1);assertEquals(200,b.getJSONArray("observations").getJSONObject(0).getLong("rx_bytes"));return new JSONObject().put("ok",true).put("batch_id",b.getString("id")).put("observations",1);});
        assertEquals(0,store.count());
    }
    @Test public void oldServerAndWrongAckKeepEvidence()throws Exception{
        store.putNetwork(row(100,System.currentTimeMillis()),System.currentTimeMillis());
        try{store.upload((u,b,t)->{throw new Store.HttpFailure(404,"0");});fail();}catch(Store.HttpFailure error){fail("old server must not permanently block");}catch(IOException expected){}
        assertEquals(1,store.count());assertTrue(store.hasPending());
        try{store.upload((u,b,t)->u.endsWith("capabilities")?new JSONObject().put("observation_schema",1):new JSONObject().put("ok",true).put("batch_id",b.getString("id")));fail();}catch(IOException expected){}
        assertEquals(1,store.count());
    }
    @Test public void versionOneUpgradePreservesPendingAndOutbox()throws Exception{
        store.close();android.content.Context c=InstrumentationRegistry.getInstrumentation().getTargetContext();
        android.database.sqlite.SQLiteDatabase database=c.openOrCreateDatabase(namespace+".db",0,null);
        database.execSQL("CREATE TABLE IF NOT EXISTS outbox(id TEXT PRIMARY KEY,kind TEXT NOT NULL,payload TEXT NOT NULL)");
        database.execSQL("CREATE TABLE IF NOT EXISTS pending(id TEXT PRIMARY KEY,payload TEXT NOT NULL)");
        database.execSQL("INSERT INTO outbox VALUES('old','events','{}')");database.execSQL("INSERT INTO pending VALUES('batch','{}')");database.setVersion(1);database.close();
        store=new Store(c,namespace);assertEquals(1,store.count());assertTrue(store.hasPending());assertTrue(store.putNetwork(row(1,System.currentTimeMillis()),System.currentTimeMillis()));
    }
}
