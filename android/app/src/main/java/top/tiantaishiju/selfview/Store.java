package top.tiantaishiju.selfview;

import android.content.*;
import android.database.Cursor;
import android.database.sqlite.*;
import android.security.keystore.*;
import android.util.Base64;
import org.json.*;
import java.net.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.security.*;
import javax.crypto.*;
import javax.crypto.spec.GCMParameterSpec;

public class Store extends SQLiteOpenHelper {
    private static final Object UPLOAD_LOCK=new Object();
    public final SharedPreferences prefs;
    private final Context context;
    public Store(Context c){this(c,"selfview");}
    Store(Context c,String namespace){
        super(c.getApplicationContext(),namespace+".db",null,2);
        context=c.getApplicationContext();prefs=context.getSharedPreferences(namespace,Context.MODE_PRIVATE);setWriteAheadLoggingEnabled(true);
    }
    @Override public void onCreate(SQLiteDatabase db){db.execSQL("CREATE TABLE outbox(id TEXT PRIMARY KEY,kind TEXT NOT NULL,payload TEXT NOT NULL)");db.execSQL("CREATE TABLE pending(id TEXT PRIMARY KEY,payload TEXT NOT NULL)");createNetworkSeen(db);}
    private void createNetworkSeen(SQLiteDatabase db){db.execSQL("CREATE TABLE IF NOT EXISTS network_seen(id TEXT PRIMARY KEY,hash TEXT NOT NULL,seen_at INTEGER NOT NULL)");}
    @Override public void onUpgrade(SQLiteDatabase db,int oldVersion,int newVersion){if(oldVersion<2)createNetworkSeen(db);}
    public void put(String kind,JSONObject obj)throws JSONException{
        // execSQL propagates disk/IO failures; only a duplicate primary key is ignored.
        getWritableDatabase().execSQL("INSERT OR IGNORE INTO outbox(id,kind,payload) VALUES(?,?,?)",new Object[]{obj.getString("id"),kind,obj.toString()});
    }
    public int count(){try(Cursor c=getReadableDatabase().rawQuery("SELECT count(*) FROM outbox",null)){c.moveToFirst();return c.getInt(0);}}
    boolean putNetwork(JSONObject row,long now)throws Exception{
        SQLiteDatabase db=getWritableDatabase();String id=row.getString("id");
        JSONObject identity=new JSONObject(row.toString());identity.remove("sampled_at");String digest=hash(identity.toString());
        db.beginTransaction();try{
            try(Cursor c=db.rawQuery("SELECT hash FROM network_seen WHERE id=?",new String[]{id})){if(c.moveToFirst()&&digest.equals(c.getString(0))){db.setTransactionSuccessful();return false;}}
            try(Cursor c=db.rawQuery("SELECT kind FROM outbox WHERE id=?",new String[]{id})){if(c.moveToFirst()&&!"observations".equals(c.getString(0)))throw new IOException("本机记录身份冲突，队列已保留");}
            db.execSQL("INSERT OR REPLACE INTO outbox(id,kind,payload) VALUES(?,'observations',?)",new Object[]{id,row.toString()});
            db.execSQL("INSERT OR REPLACE INTO network_seen VALUES(?,?,?)",new Object[]{id,digest,now});
            db.delete("network_seen","seen_at<?",new String[]{Long.toString(now-3*86400000L)});
            db.setTransactionSuccessful();return true;
        }finally{db.endTransaction();}
    }
    public boolean hasPending(){try(Cursor c=getReadableDatabase().rawQuery("SELECT 1 FROM pending LIMIT 1",null)){return c.moveToFirst();}}
    public boolean paired(){return prefs.contains("token")&&prefs.contains("url");}
    public static String hash(String s)throws Exception{byte[] bytes=MessageDigest.getInstance("SHA-256").digest(s.getBytes(StandardCharsets.UTF_8));char[] digits="0123456789abcdef".toCharArray(),result=new char[bytes.length*2];for(int i=0;i<bytes.length;i++){int b=bytes[i]&255;result[i*2]=digits[b>>>4];result[i*2+1]=digits[b&15];}return new String(result);}
    private SecretKey key()throws Exception{
        KeyStore ks=KeyStore.getInstance("AndroidKeyStore");ks.load(null);
        if(!ks.containsAlias("selfview-upload")){KeyGenerator generator=KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES,"AndroidKeyStore");generator.init(new KeyGenParameterSpec.Builder("selfview-upload",KeyProperties.PURPOSE_ENCRYPT|KeyProperties.PURPOSE_DECRYPT).setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build());generator.generateKey();}
        return (SecretKey)ks.getKey("selfview-upload",null);
    }
    private SharedPreferences.Editor encryptedToken(String token)throws Exception{
        Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");cipher.init(Cipher.ENCRYPT_MODE,key());
        return prefs.edit().putString("token",Base64.encodeToString(cipher.doFinal(token.getBytes(StandardCharsets.UTF_8)),Base64.NO_WRAP)).putString("iv",Base64.encodeToString(cipher.getIV(),Base64.NO_WRAP));
    }
    public void saveToken(String token)throws Exception{if(!encryptedToken(token).commit())throw new IOException("设备凭据保存未完成");}
    public void saveConnection(String url,JSONObject result)throws Exception{
        SharedPreferences.Editor e=encryptedToken(result.getString("token"));
        if(!e.putString("url",url).putString("device_id",result.getString("device_id")).putString("name",result.getString("name")).putString("space_name",result.optString("space_name","")).putString("sync_blocked","").putString("upload_error","").putLong("retry_not_before",0).commit())throw new IOException("连接信息保存未完成");
    }
    public void pair(String url,String code)throws Exception{pair(url,code,Store::post);}
    void pair(String url,String code,Transport transport)throws Exception{
        String target=cleanUrl(url);boolean backlog=count()>0||hasPending();
        JSONObject request=new JSONObject().put("code",code).put("expected_platform","android");
        if(paired()&&backlog){
            if(!target.equals(prefs.getString("url","")))throw new IOException("仍有待传记录，请先修复原服务器连接");
            request.put("expected_device_id",prefs.getString("device_id",""));
        }
        JSONObject result=transport.send(target+"/api/v1/enroll",request,null);
        if(!"android".equals(result.optString("platform")))throw new IOException("配对码设备类型不符，请为 Android 生成配对码");
        if(paired()&&backlog&&!result.getString("device_id").equals(prefs.getString("device_id","")))throw new IOException("请使用原设备的修复配对码，本机待传数据保留");
        saveConnection(target,result);
    }
    public String token()throws Exception{Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");cipher.init(Cipher.DECRYPT_MODE,key(),new GCMParameterSpec(128,Base64.decode(prefs.getString("iv",""),Base64.NO_WRAP)));return new String(cipher.doFinal(Base64.decode(prefs.getString("token",""),Base64.NO_WRAP)),StandardCharsets.UTF_8);}
    public static String cleanUrl(String text)throws Exception{
        URI u=new URI(text.trim());boolean local=BuildConfig.DEBUG&&"http".equalsIgnoreCase(u.getScheme())&&java.util.Arrays.asList("10.0.2.2","127.0.0.1","localhost").contains(u.getHost());
        if((!"https".equalsIgnoreCase(u.getScheme())&&!local)||u.getHost()==null||u.getUserInfo()!=null||u.getQuery()!=null||u.getFragment()!=null)throw new IOException("请输入不含账号密码的 HTTPS 服务器地址");return text.trim().replaceAll("/+$","");
    }
    public static class HttpFailure extends IOException {
        public final int code;public final long retryDelay;
        HttpFailure(int value,String retry){super("服务器返回 "+value+(value==401?"，请在网站为原设备重新配对":""));code=value;long seconds=0;try{seconds=Long.parseLong(retry);}catch(Exception ignored){}retryDelay=Math.max(0,Math.min(21600,seconds))*1000;}
        boolean permanent(){return code>=300&&code<500&&code!=408&&code!=425&&code!=429;}
    }
    public static JSONObject post(String address,JSONObject body,String token)throws Exception{
        HttpURLConnection connection=(HttpURLConnection)new URL(address).openConnection();connection.setInstanceFollowRedirects(false);
        connection.setConnectTimeout(15000);connection.setReadTimeout(15000);connection.setRequestMethod("POST");connection.setDoOutput(true);connection.setRequestProperty("Content-Type","application/json");if(token!=null)connection.setRequestProperty("Authorization","Bearer "+token);
        try{byte[] bytes=body.toString().getBytes(StandardCharsets.UTF_8);connection.setFixedLengthStreamingMode(bytes.length);try(OutputStream out=connection.getOutputStream()){out.write(bytes);}int code=connection.getResponseCode();if(code<200||code>=300)throw new HttpFailure(code,connection.getHeaderField("Retry-After"));try(InputStream in=connection.getInputStream();ByteArrayOutputStream out=new ByteArrayOutputStream()){byte[] buf=new byte[4096];int n;while((n=in.read(buf))!=-1){out.write(buf,0,n);if(out.size()>1000000)throw new IOException("响应过大");}return new JSONObject(out.toString("UTF-8"));}}finally{connection.disconnect();}
    }
    interface Transport {JSONObject send(String address,JSONObject body,String token)throws Exception;}
    public void upload()throws Exception{upload(Store::post);}
    void upload(Transport transport)throws Exception{synchronized(UPLOAD_LOCK){uploadOnce(transport);}}
    private JSONObject frozenBatch()throws Exception{
        SQLiteDatabase db=getWritableDatabase();db.beginTransaction();
        try{
            try(Cursor c=db.rawQuery("SELECT payload FROM pending LIMIT 1",null)){if(c.moveToFirst()){JSONObject result=new JSONObject(c.getString(0));db.setTransactionSuccessful();return result;}}
            JSONArray events=new JSONArray(),positions=new JSONArray(),observations=new JSONArray();long lastRow=0;double location=prefs.getLong("location_uploaded_until",0)/1000.0;
            try(Cursor c=db.rawQuery("SELECT rowid,kind,payload FROM outbox ORDER BY rowid LIMIT 1000",null)){while(c.moveToNext()){lastRow=c.getLong(0);JSONObject item=new JSONObject(c.getString(2));switch(c.getString(1)){case "events":events.put(item);break;case "observations":observations.put(item);break;case "positions":positions.put(item);location=Math.max(location,item.getDouble("ts"));break;default:throw new IOException("未知本机记录类型，数据已保留");}}}
            double observed=prefs.getLong("usage_until",0)/1000.0,confirmed=observed;
            try(Cursor c=db.rawQuery("SELECT payload FROM outbox WHERE kind='events' AND rowid>?",new String[]{Long.toString(lastRow)})){while(c.moveToNext())confirmed=Math.min(confirmed,new JSONObject(c.getString(0)).getDouble("ts"));}
            JSONObject status=RecorderState.snapshot(context,prefs).put("usage_collected_until",confirmed).put("usage_observed_until",observed).put("location_collected_until",location).put("location_observed_until",prefs.getLong("location_until",0)/1000.0).put("queue_size",Math.max(0,count()-events.length()-positions.length()-observations.length()));
            JSONObject batch=new JSONObject().put("id",java.util.UUID.randomUUID().toString()).put("events",events).put("positions",positions).put("status",status);
            if(observations.length()>0)batch.put("observations",observations);
            ContentValues values=new ContentValues();values.put("id",batch.getString("id"));values.put("payload",batch.toString());db.insertOrThrow("pending",null,values);db.setTransactionSuccessful();return batch;
        }finally{db.endTransaction();}
    }
    private void uploadOnce(Transport transport)throws Exception{
        if(!paired())return;JSONObject batch=frozenBatch();
        JSONArray evidence=batch.optJSONArray("observations");
        if(evidence!=null&&evidence.length()>0){
            try{JSONObject capability=transport.send(prefs.getString("url","")+"/ingest/v1/capabilities",new JSONObject(),token());if(capability.optInt("observation_schema")!=1)throw new IOException("服务器需要先升级；新记录已保留");}
            catch(HttpFailure error){if(error.code==404||error.code==405)throw new IOException("服务器需要先升级到0.6.0；新记录保留并稍后重试");throw error;}
        }
        JSONObject response=transport.send(prefs.getString("url","")+"/ingest/v1/batch",batch,token());
        if(!response.optBoolean("ok")||!batch.getString("id").equals(response.optString("batch_id")))throw new IOException("服务器尚未确认对应批次，数据保留在本机");
        if(evidence!=null&&evidence.length()>0&&response.optInt("observations",-1)!=evidence.length())throw new IOException("服务器尚未确认流量证据数量，本机队列保留");
        SQLiteDatabase db=getWritableDatabase();db.beginTransaction();try{for(String kind:new String[]{"events","positions","observations"}){JSONArray rows=batch.optJSONArray(kind);if(rows!=null)for(int i=0;i<rows.length();i++){
            JSONObject row=rows.getJSONObject(i);if("observations".equals(kind))db.delete("outbox","id=? AND payload=?",new String[]{row.getString("id"),row.toString()});else db.delete("outbox","id=? AND kind=?",new String[]{row.getString("id"),kind});
        }}db.delete("pending","id=?",new String[]{batch.getString("id")});db.setTransactionSuccessful();}finally{db.endTransaction();}
        long location=(long)(batch.getJSONObject("status").optDouble("location_collected_until",0)*1000);
        prefs.edit().putLong("last_ack_snapshot_at",(long)(batch.getJSONObject("status").optDouble("status_sampled_at",0)*1000)).putLong("location_uploaded_until",Math.max(location,prefs.getLong("location_uploaded_until",0))).putLong("uploaded",System.currentTimeMillis()).putString("upload_error","").putString("sync_blocked","").putLong("retry_not_before",0).commit();
    }
}
