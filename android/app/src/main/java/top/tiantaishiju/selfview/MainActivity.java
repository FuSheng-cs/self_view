package top.tiantaishiju.selfview;

import android.Manifest;
import android.app.*;
import android.content.*;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.*;
import android.provider.Settings;
import android.view.*;
import android.widget.*;
import org.json.JSONObject;

public class MainActivity extends Activity {
    private final int INK=Color.rgb(24,50,71), MUTED=Color.rgb(97,117,136), BLUE=Color.rgb(39,100,161), GREEN=Color.rgb(23,134,121);
    private Store store;
    private LinearLayout content,connectionBox,permissionBox;
    private TextView headline,explanation,connectionName,usageTime,locationTime,uploadTime,queue,errorText,usageState,locationState,backgroundState,notificationState,pairingError,workerState,locationDetail,networkDetail;
    private EditText server,code;
    private Button primary,syncButton,pairButton,connectionSettings;
    private ScrollView scroll;
    private boolean syncing=false,pairing=false,pausing=false;
    private long syncStarted,lastWaitedUpload;
    private final Handler handler=new Handler(Looper.getMainLooper());
    private final java.util.concurrent.ExecutorService io=java.util.concurrent.Executors.newSingleThreadExecutor();

    @Override public void onCreate(Bundle state){
        super.onCreate(state);store=new Store(this);
        scroll=new ScrollView(this);scroll.setFillViewport(true);scroll.setBackgroundColor(Color.rgb(244,247,251));
        content=column();content.setPadding(dp(20),dp(20),dp(20),dp(25));scroll.addView(content);setContentView(scroll);
        scroll.setOnApplyWindowInsetsListener((v,insets)->{
            int top,bottom;if(Build.VERSION.SDK_INT>=30){android.graphics.Insets bars=insets.getInsets(WindowInsets.Type.systemBars()|WindowInsets.Type.displayCutout());top=bars.top;bottom=bars.bottom;}else{top=insets.getSystemWindowInsetTop();bottom=insets.getSystemWindowInsetBottom();}
            v.setPadding(0,top,0,bottom);return insets;
        });scroll.requestApplyInsets();
        label(content,"self view",26,INK,true);label(content,"记录在这里，生活照常。",14,MUTED,false);
        LinearLayout status=card();headline=label(status,"准备开始记录",23,INK,true);explanation=label(status,"",13,MUTED,false);
        primary=button(status,"开始记录",true,v->{if(store.prefs.getBoolean("enabled",false))pause();else start();});
        button(status,"查看我的记录",false,v->openWebsite());

        LinearLayout connection=card();connectionName=label(connection,"连接手机",16,INK,true);
        connectionSettings=button(connection,"连接设置",false,v->{connectionBox.setVisibility(connectionBox.getVisibility()==View.VISIBLE?View.GONE:View.VISIBLE);});
        connectionBox=column();connection.addView(connectionBox);
        label(connectionBox,"在网站“设备”页生成一次性配对码，再输入下面的连接信息。",13,MUTED,false);
        server=input(connectionBox,"服务器地址",getIntent().hasExtra("server_url")?getIntent().getStringExtra("server_url"):store.prefs.getString("url","https://selfview.tiantaishiju.top"));
        server.setInputType(android.text.InputType.TYPE_CLASS_TEXT|android.text.InputType.TYPE_TEXT_VARIATION_URI);
        code=input(connectionBox,"一次性配对码",getIntent().getStringExtra("pair_code")==null?"":getIntent().getStringExtra("pair_code"));
        pairButton=button(connectionBox,"连接这台手机",true,v->pair());
        pairingError=label(connectionBox,"",12,Color.rgb(149,95,31),false);pairingError.setVisibility(View.GONE);
        label(connectionBox,"重新连接前请先暂停记录。凭据失效时，请使用网站原设备的修复配对码，本机待传数据会保留。",12,MUTED,false);
        connectionBox.setVisibility(store.paired()?View.GONE:View.VISIBLE);connectionSettings.setVisibility(store.paired()?View.VISIBLE:View.GONE);

        permissionBox=card();label(permissionBox,"记录权限",16,INK,true);
        usageState=permissionRow("应用使用情况",()->open(new Intent(Settings.ACTION_USAGE_ACCESS_SETTINGS,Uri.parse("package:"+getPackageName()))));
        locationState=permissionRow("位置采样",this::requestLocation);
        backgroundState=permissionRow("后台定位恢复",()->{if(!locationAllowed()){message("请先允许位置采样，再在系统权限中设置始终允许");return;}open(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,Uri.parse("package:"+getPackageName())));});
        notificationState=permissionRow("记录通知",this::requestNotifications);
        label(permissionBox,"可以先开启应用记录，之后再授权定位。拒绝一项权限不会阻止其他已授权的记录。",12,MUTED,false);

        LinearLayout sync=card();label(sync,"最近的记录",16,INK,true);
        usageTime=row(sync,"应用采集截至");locationTime=row(sync,"位置采样截至");uploadTime=row(sync,"上传确认时间");queue=row(sync,"本机待上传");
        workerState=row(sync,"最近后台任务");locationDetail=label(sync,"",12,MUTED,false);
        networkDetail=label(sync,"应用流量等待系统历史记录",12,MUTED,false);
        syncButton=button(sync,"现在同步",false,v->sync());
        errorText=label(sync,"",12,Color.rgb(149,95,31),false);

        LinearLayout more=card();label(more,"后台与省电",16,INK,true);
        label(more,"静止时目标约5分钟采样，移动时约1分钟；新位置约5分钟批量补传，其余约15分钟尝试同步。样本过旧时自动尝试系统定位，GPS单次最多30秒并有冷却间隔。系统休眠、断网或后台限制仍可能推迟执行。",13,MUTED,false);
        button(more,"检查后台运行设置",false,v->open(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,Uri.parse("package:"+getPackageName()))));
        button(more,"查看电池优化设置",false,v->open(new Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)));
        if("vivo".equalsIgnoreCase(Build.MANUFACTURER))label(more,"OriginOS：允许自启动和后台运行，可在最近任务中加锁。“允许后台高耗电”是系统的后台许可名称。",12,MUTED,false);
        button(more,"检查一次当前位置",false,v->{if(!store.paired()||!store.prefs.getBoolean("enabled",false)||!locationAllowed()){message("请先连接设备、授权定位并开始记录");return;}try{startForegroundService(new Intent(this,LocationService.class).setAction("sample"));message("正在请求新位置，GPS最多约30秒，随后恢复省电采样");}catch(Exception error){message("定位暂未启动，请检查系统定位和权限");}});
        label(content,"记录应用标识、使用时段、位置及系统应用流量字节。流量约15分钟补读一次，系统时间桶通常跨小时，不能判断具体内容。不会读取聊天、网络内容、屏幕或键盘内容。",12,MUTED,false);
        label(content,"Self View "+BuildConfig.VERSION_NAME+(BuildConfig.DEBUG?" · 独立测试版":""),11,MUTED,false);
        refresh();
    }
    private LinearLayout column(){LinearLayout v=new LinearLayout(this);v.setOrientation(LinearLayout.VERTICAL);return v;}
    private int dp(int n){return Math.round(n*getResources().getDisplayMetrics().density);}
    private GradientDrawable background(int color,int radius){GradientDrawable d=new GradientDrawable();d.setColor(color);d.setCornerRadius(dp(radius));return d;}
    private LinearLayout card(){LinearLayout v=column();v.setPadding(dp(18),dp(15),dp(18),dp(15));v.setBackground(background(Color.WHITE,15));LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(-1,-2);p.topMargin=dp(16);content.addView(v,p);return v;}
    private TextView label(LinearLayout parent,String value,int size,int color,boolean bold){TextView t=new TextView(this);t.setText(value);t.setTextSize(size);t.setTextColor(color);t.setPadding(0,dp(5),0,dp(7));if(bold)t.setTypeface(Typeface.DEFAULT,Typeface.BOLD);parent.addView(t);return t;}
    private Button button(LinearLayout parent,String text,boolean filled,View.OnClickListener action){Button b=new Button(this);b.setText(text);b.setAllCaps(false);b.setTextSize(14);b.setMinHeight(dp(48));b.setPadding(dp(10),dp(10),dp(10),dp(10));b.setTextColor(filled?Color.WHITE:BLUE);b.setBackground(background(filled?BLUE:Color.rgb(237,244,250),10));b.setOnClickListener(action);LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(-1,-2);p.topMargin=dp(10);parent.addView(b,p);return b;}
    private EditText input(LinearLayout parent,String hint,String value){label(parent,hint,12,MUTED,false);EditText e=new EditText(this);e.setTextSize(14);e.setSingleLine(true);e.setHint(hint);e.setText(value);e.setPadding(dp(12),dp(12),dp(12),dp(12));e.setBackground(background(Color.rgb(245,248,252),8));parent.addView(e,new LinearLayout.LayoutParams(-1,dp(48)));return e;}
    private TextView row(LinearLayout parent,String title){LinearLayout r=new LinearLayout(this);r.setPadding(0,dp(7),0,dp(7));TextView l=new TextView(this);l.setText(title);l.setTextSize(12);l.setTextColor(MUTED);r.addView(l,new LinearLayout.LayoutParams(0,-2,1));TextView value=new TextView(this);value.setTextSize(12);value.setTextColor(INK);value.setMaxWidth(dp(190));value.setGravity(Gravity.END);r.addView(value);parent.addView(r);return value;}
    private TextView permissionRow(String title,Runnable action){LinearLayout r=column();TextView name=label(r,title,14,INK,false);TextView value=label(r,"去开启",12,BLUE,true);r.setPadding(0,dp(5),0,dp(5));r.setMinimumHeight(dp(58));r.setClickable(true);r.setFocusable(true);r.setContentDescription(title+"权限设置");r.setOnClickListener(v->action.run());permissionBox.addView(r);return value;}
    private boolean locationAllowed(){return checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION)==PackageManager.PERMISSION_GRANTED;}
    private boolean notificationAllowed(){return ((NotificationManager)getSystemService(NOTIFICATION_SERVICE)).areNotificationsEnabled();}
    private void message(String text){Toast.makeText(this,text,Toast.LENGTH_LONG).show();}
    private void open(Intent intent){try{startActivity(intent);}catch(Exception error){message("请在系统设置中打开 Self View 的对应权限");}}
    private void openWebsite(){open(new Intent(Intent.ACTION_VIEW,Uri.parse(store.prefs.getString("url","https://selfview.tiantaishiju.top"))));}
    private void ui(Runnable action){runOnUiThread(()->{if(!isFinishing()&&!isDestroyed())action.run();});}
    private void requestLocation(){
        if(store.prefs.getBoolean("asked_location",false)&&!shouldShowRequestPermissionRationale(Manifest.permission.ACCESS_FINE_LOCATION)&&!shouldShowRequestPermissionRationale(Manifest.permission.ACCESS_COARSE_LOCATION)&&!RecorderState.fine(this)){open(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,Uri.parse("package:"+getPackageName())));return;}
        Runnable ask=()->{store.prefs.edit().putBoolean("asked_location",true).commit();requestPermissions(new String[]{Manifest.permission.ACCESS_FINE_LOCATION,Manifest.permission.ACCESS_COARSE_LOCATION},12);};
        if(shouldShowRequestPermissionRationale(Manifest.permission.ACCESS_FINE_LOCATION)||shouldShowRequestPermissionRationale(Manifest.permission.ACCESS_COARSE_LOCATION))new AlertDialog.Builder(this).setTitle("位置用于路线和停留").setMessage("可以只允许大致位置；关闭此权限也不会停止已授权的应用使用记录。").setNegativeButton("暂不开启",null).setPositiveButton("继续授权",(d,w)->ask.run()).show();else ask.run();
    }
    private void requestNotifications(){
        if(Build.VERSION.SDK_INT<33||store.prefs.getBoolean("asked_notifications",false)&&!shouldShowRequestPermissionRationale(Manifest.permission.POST_NOTIFICATIONS)){open(new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE,getPackageName()));return;}
        Runnable ask=()->{store.prefs.edit().putBoolean("asked_notifications",true).commit();requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS},13);};
        if(shouldShowRequestPermissionRationale(Manifest.permission.POST_NOTIFICATIONS))new AlertDialog.Builder(this).setTitle("通知用于查看与暂停记录").setMessage("不开启通知时，系统任务仍可同步；记录状态通知会受系统控制。").setNegativeButton("暂不开启",null).setPositiveButton("继续授权",(d,w)->ask.run()).show();else ask.run();
    }
    private void pair(){
        if(pairing)return;if(store.paired()&&store.prefs.getBoolean("enabled",false)){message("请先暂停记录，再连接或修复配对；本机数据会保留");return;}
        String c=code.getText().toString().trim(),u=server.getText().toString();if(c.isEmpty()){code.setError("请填写网站生成的一次性配对码");return;}
        pairingError.setVisibility(View.GONE);pairing=true;pairButton.setEnabled(false);pairButton.setText("正在连接…");
        io.execute(()->{try{
            store.pair(u,c);UploadWorker.schedule(this);UploadWorker.now(this,"pair_recovery");
            ui(()->{code.setText("");pairingError.setVisibility(View.GONE);connectionBox.setVisibility(View.GONE);refresh();message("连接成功，本机待传数据会自动补传");});
        }catch(Exception error){ui(()->{pairingError.setText("连接未完成："+error.getMessage());pairingError.setVisibility(View.VISIBLE);});}
        finally{ui(()->{pairing=false;pairButton.setEnabled(true);pairButton.setText("连接这台手机");});}});
    }
    private void start(){
        if(!store.paired()){connectionBox.setVisibility(View.VISIBLE);scroll.smoothScrollTo(0,((View)connectionBox.getParent()).getTop());return;}
        if(!UsageWorker.allowed(this)&&!locationAllowed()){message("至少开启应用使用情况或位置权限，才能开始记录");return;}
        try{UsageWorker.resume(this);UploadWorker.schedule(this);RecorderState.tryLocation(this,true);sync();}catch(Exception error){message("开始未完成，请检查本机状态后重试；已有数据保留");}refresh();
    }
    private void pause(){
        long until;try{until=UsageWorker.requestPause(this);}catch(Exception error){message("暂停状态未能保存，请稍后重试");return;}pausing=true;stopService(new Intent(this,LocationService.class));
        io.execute(()->{try{UsageWorker.finishPause(this,until);}catch(Exception error){store.prefs.edit().putString("usage_error","暂停已生效，末段记录等待重试").commit();}UploadWorker.now(this,"pause_flush");ui(()->{pausing=false;refresh();});});refresh();message("已暂停新记录，已有待传数据仍会补传");
    }
    private void sync(){if(!store.paired()){message("请先连接设备");return;}if(syncing)return;syncing=true;syncStarted=System.currentTimeMillis();syncButton.setEnabled(false);syncButton.setText("正在安排同步…");io.execute(()->{try{if(store.prefs.getBoolean("enabled",false))UsageWorker.collect(this);if(!RecorderState.network(this))store.prefs.edit().putString("upload_error","暂时没有网络，记录保留在本机，联网后自动补传").commit();UploadWorker.now(this,"manual");ui(()->{syncButton.setText("等待上传确认…");refresh();});}catch(Exception e){ui(()->{syncing=false;syncButton.setEnabled(true);syncButton.setText("现在同步");message("暂未完成同步，请查看记录状态");});}});}
    private String when(long ms){if(ms==0)return "尚无记录";java.text.SimpleDateFormat f=new java.text.SimpleDateFormat("MM-dd HH:mm",java.util.Locale.CHINA);f.setTimeZone(java.util.TimeZone.getTimeZone("Asia/Shanghai"));return f.format(new java.util.Date(ms));}
    private void refresh(){boolean paired=store.paired(),enabled=store.prefs.getBoolean("enabled",false),usage=UsageWorker.allowed(this),location=locationAllowed();
        headline.setText(!paired?"先连接这台手机":!enabled?"记录已暂停":usage||location?"记录已开启":"需要检查记录权限");
        headline.setTextColor(enabled&&(usage||location)?GREEN:INK);
        explanation.setText(!paired?"在网站生成配对码，连接后完成下面的权限设置。":!enabled?"暂停期间不采集新数据，已有记录仍保存在本机和网站。":usage&&location?(LocationService.running?"应用采集和定位服务已启用，可以返回桌面，后台自动同步。":"应用记录可继续，定位等待系统恢复；详见下方状态。"):(usage?"位置尚未授权，应用使用记录和后台同步仍可继续。":"应用使用情况尚未授权；已授权的位置采样可继续。"));
        if(enabled&&location&&"stale".equals(RecorderState.locationHealth(this,store.prefs)))explanation.setText("位置采样出现延迟，正在自动恢复；应用记录和已有待传数据仍保留。可在下方查看最近位置与恢复状态。");
        primary.setText(pausing?"正在暂停…":!paired?"开始连接":enabled?"暂停记录":"开始记录");primary.setEnabled(!pausing);
        connectionSettings.setVisibility(paired?View.VISIBLE:View.GONE);
        String spaceName=store.prefs.getString("space_name","");
        if(spaceName.isEmpty())spaceName=store.prefs.getString("url","").contains("/s/partner")?"她的空间":"我的空间";
        connectionName.setText(paired?"已连接 · "+spaceName+" · "+store.prefs.getString("name","这台手机"):"1. 连接手机");
        usageState.setText(usage?"已开启":"去开启 · 用于统计应用前台时长");usageState.setTextColor(usage?GREEN:BLUE);
        locationState.setText(location?(checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)==PackageManager.PERMISSION_GRANTED?"已允许精确定位":"仅大致位置 · 可开启精确定位"):"去授权 · 用于路线和停留记录");locationState.setTextColor(location?GREEN:BLUE);
        boolean background=Build.VERSION.SDK_INT<29||checkSelfPermission(Manifest.permission.ACCESS_BACKGROUND_LOCATION)==PackageManager.PERMISSION_GRANTED;backgroundState.setText(background?"已允许 · 系统允许时可恢复后台定位":"查看系统权限 · 始终允许有助于被回收后恢复");backgroundState.setTextColor(background?GREEN:BLUE);
        notificationState.setText(notificationAllowed()?"已开启":"去开启 · 方便查看记录状态和暂停");notificationState.setTextColor(notificationAllowed()?GREEN:BLUE);
        usageTime.setText(when(store.prefs.getLong("usage_until",0)));locationTime.setText(when(store.prefs.getLong("location_until",0)));uploadTime.setText(when(store.prefs.getLong("uploaded",0)));queue.setText(store.count()+" 条");
        String traffic=store.prefs.getString("network_collection_state","not_collected");
        networkDetail.setText("应用流量 · "+("available".equals(traffic)?"已读取系统历史时间桶":"permission_denied".equals(traffic)?"使用情况权限不足，其他记录继续":"partial".equals(traffic)?"系统仅返回部分记录":"no_buckets".equals(traffic)?"系统暂未提供完整时间桶":"等待系统历史记录")+"\n最近补读："+when(store.prefs.getLong("network_collected_at",0)));
        workerState.setText(when(store.prefs.getLong("worker_at",0)));String detail=RecorderState.locationDescription(this,store.prefs);long sampled=store.prefs.getLong("location_until",0);if(sampled>0)detail+="\n最近位置距今约"+Math.max(0,(System.currentTimeMillis()-sampled)/60000)+"分钟";String source=store.prefs.getString("location_last_source","");if(!source.isEmpty())detail+=" · "+source;locationDetail.setText(detail);
        String error=store.prefs.getString("upload_error","");if(error.isEmpty())error=store.prefs.getString("usage_error","");if(error.isEmpty()&&store.prefs.getLong("uploaded",0)<lastWaitedUpload)error="暂未收到上传确认；联网后会自动重试，数据保留在本机。";errorText.setText(error);errorText.setVisibility(error.isEmpty()?View.GONE:View.VISIBLE);
        if(syncing&&(store.prefs.getLong("uploaded",0)>=syncStarted||System.currentTimeMillis()-syncStarted>30000)){boolean confirmed=store.prefs.getLong("uploaded",0)>=syncStarted;syncing=false;syncButton.setEnabled(true);syncButton.setText("现在同步");if(confirmed){lastWaitedUpload=0;message("服务器已确认收到数据");}else{lastWaitedUpload=syncStarted;errorText.setText("暂未收到上传确认；联网后会自动重试，数据保留在本机。");errorText.setVisibility(View.VISIBLE);}}
        if(!syncing)syncButton.setEnabled(paired);
    }
    private final Runnable tick=new Runnable(){public void run(){refresh();handler.postDelayed(this,5000);}};
    @Override public void onRequestPermissionsResult(int requestCode,String[] permissions,int[] results){super.onRequestPermissionsResult(requestCode,permissions,results);if(requestCode==12&&store.paired())RecorderState.tryLocation(this,true);refresh();}
    @Override public void onResume(){super.onResume();if(store.paired()){UploadWorker.schedule(this);RecorderState.tryLocation(this,true);io.execute(()->{try{UsageWorker.completePendingPause(this);JSONObject snapshot=RecorderState.snapshot(this,store.prefs);String permissions=snapshot.optBoolean("permission_usage")+":"+snapshot.optString("permission_location")+":"+snapshot.optBoolean("permission_background_location")+":"+snapshot.optBoolean("notification_enabled")+":"+snapshot.optBoolean("location_enabled")+":"+snapshot.optBoolean("background_restricted");boolean changed=!permissions.equals(store.prefs.getString("permission_signature",""));store.prefs.edit().putString("permission_signature",permissions).commit();if(changed||SyncEngine.due(this)||store.hasPending())UploadWorker.now(this,changed?"permissions_changed":"app_recovery");}catch(Exception ignored){UploadWorker.now(this,"app_recovery");}});}handler.removeCallbacks(tick);handler.post(tick);}
    @Override public void onPause(){handler.removeCallbacks(tick);super.onPause();}
    @Override public void onDestroy(){handler.removeCallbacksAndMessages(null);io.execute(()->store.close());io.shutdown();super.onDestroy();}
}
