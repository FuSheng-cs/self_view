package top.tiantaishiju.selfview;

import android.location.Location;

/** Scheduling decisions are driven by sample age, not by a successful subscription. */
final class LocationPolicy {
    static final long STATIC_INTERVAL=5*60_000L, MOVING_INTERVAL=60_000L, CHECK_INTERVAL=60_000L;
    static final long LOCATION_UPLOAD_INTERVAL=5*60_000L, MAX_HISTORY_AGE=24*60*60_000L;
    static final long GPS_DURATION=30_000L;
    private LocationPolicy(){}
    static long interval(boolean moving){return moving?MOVING_INTERVAL:STATIC_INTERVAL;}
    static long staleAfter(boolean moving){return moving?2*60_000L:7*60_000L;}
    static long sampleAge(long newestSample,long startedAt,long now){
        long reference=Math.max(newestSample,startedAt);
        return reference>0?Math.max(0,now-reference):Long.MAX_VALUE;
    }
    static boolean recoveryDue(long age,boolean moving,long now,long lastAttempt){
        return age>=staleAfter(moving)&&(lastAttempt==0||now<lastAttempt||now-lastAttempt>=interval(moving));
    }
    static boolean gpsDue(long age,float accuracy,boolean moving,boolean fine,long now,long lastAttempt){
        if(!fine)return false;
        long cooldown=moving?5*60_000L:15*60_000L;
        boolean needed=age>=staleAfter(moving)||(accuracy>80&&accuracy<=100000);
        return needed&&(lastAttempt==0||now<lastAttempt||now-lastAttempt>=cooldown);
    }
    static boolean uploadDue(long now,long uploaded,long retryAt,boolean queued,boolean pending,boolean periodicDue,boolean networkReturned){
        if(now<retryAt)return false;
        return periodicDue||(queued&&(now<uploaded||now-uploaded>=LOCATION_UPLOAD_INTERVAL))
            ||((queued||pending)&&(networkReturned||retryAt>0));
    }
    static boolean valid(Location p,long now,long recordingFloor){
        return p!=null&&p.getTime()>=recordingFloor&&p.getTime()>=now-MAX_HISTORY_AGE&&p.getTime()<=now+60_000
            &&Double.isFinite(p.getLatitude())&&Math.abs(p.getLatitude())<=90
            &&Double.isFinite(p.getLongitude())&&Math.abs(p.getLongitude())<=180
            &&p.hasAccuracy()&&Float.isFinite(p.getAccuracy())&&p.getAccuracy()>=0&&p.getAccuracy()<=100000;
    }
}
