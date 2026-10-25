package top.tiantaishiju.selfview;

import android.app.Activity;
import android.os.Bundle;
import android.view.WindowInsets;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.net.Uri;

/** Local-only WebView harness. This activity is absent from the release APK. */
public class WebPreviewActivity extends Activity {
    private WebView web;
    @Override public void onCreate(Bundle state){
        super.onCreate(state);web=new WebView(this);android.widget.FrameLayout frame=new android.widget.FrameLayout(this);frame.addView(web,new android.widget.FrameLayout.LayoutParams(-1,-1));setContentView(frame);
        frame.setOnApplyWindowInsetsListener((v,insets)->{android.graphics.Insets bars=insets.getInsets(WindowInsets.Type.systemBars());v.setPadding(0,bars.top,0,bars.bottom);return insets;});frame.requestApplyInsets();
        web.getSettings().setJavaScriptEnabled(true);web.getSettings().setDomStorageEnabled(true);
        web.getSettings().setAllowFileAccess(false);web.getSettings().setAllowContentAccess(false);
        web.getSettings().setGeolocationEnabled(false);web.getSettings().setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        web.setWebViewClient(new WebViewClient(){@Override public boolean shouldOverrideUrlLoading(WebView view,android.webkit.WebResourceRequest request){Uri u=request.getUrl();return !"http".equals(u.getScheme())||!"10.0.2.2".equals(u.getHost())||u.getPort()!=47867;}});
        web.loadUrl("http://10.0.2.2:47867/?view=overview");
    }
    @Override public void onDestroy(){web.destroy();super.onDestroy();}
}
