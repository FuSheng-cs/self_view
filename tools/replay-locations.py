"""Compare recorded old reports with stay-v2, exporting aggregates only."""
import argparse
from datetime import date as Date, timedelta
import json
import os
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from server import analytics


def metrics(stays):
    return {"stays":len(stays),"named":sum(s.get('place_id') is not None for s in stays),
            "approximate":sum(s['confidence']=='approximate' for s in stays),
            "observed_minutes":round(sum(s['duration'] for s in stays)/60,2),
            "supported_named_minutes":round(sum(s.get('confirmed_seconds',s['duration'] if s['confidence']=='supported' else 0)
                for s in stays if s.get('place_id'))/60,2),
            "short_visits":sum(s.get('short_visit',False) for s in stays)}


def compare(reports):
    rows=[]
    for report in reports:
        if report.get('location_algorithm','stay-v1')!='stay-v1':
            raise ValueError('Input already uses a newer location algorithm; retain the pre-update export as the baseline')
        points_count=0;new_stays=[]
        for track in report['tracks']:
            pts=[dict(lon=p[0],lat=p[1],ts=p[2],accuracy=p[3]) for seg in track['segments'] for p in seg]
            points_count+=len(pts)
            _,found=analytics.derive_track(pts,report['places']);new_stays.extend(found)
        rows.append({'date':report['date'],'input_accepted_points':points_count,
                     'before':metrics(report['stays']),'after':metrics(new_stays)})
    from server.location_model import VERSION
    return {'candidate':VERSION,'rows':rows,'raw_coordinates_included':False,
            'scope':'same accepted track points; pre-update report stays are the baseline',
            'accuracy_claim':'Yield comparison only. Independent location/time labels are required for actual accuracy.'}


def fetch(args):
    import httpx
    first=Date.fromisoformat(args.start)
    with httpx.Client(base_url='https://selfview.tiantaishiju.top',trust_env=False,proxy=os.environ.get('HTTPS_PROXY'),timeout=45) as c:
        c.post('/api/v1/login',json={'password':args.password_file.read_text(encoding='utf-8').strip()}).raise_for_status()
        try:
            reports=[]
            for i in range(args.days):
                response=c.get('/api/v1/day',params={'date':(first+timedelta(days=i)).isoformat()})
                response.raise_for_status();reports.append(response.json())
            return reports
        finally:c.post('/api/v1/logout',headers={'Origin':'https://selfview.tiantaishiju.top'}).raise_for_status()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    source=p.add_mutually_exclusive_group(required=True)
    source.add_argument('--input',type=Path,help='one old day report, or a JSON list of reports')
    source.add_argument('--live-read-only',action='store_true',help='Explicitly read the current pre-update website; never save raw responses')
    p.add_argument('--start',default='2026-10-18');p.add_argument('--days',type=int,default=7,choices=range(1,8))
    p.add_argument('--password-file',type=Path,default=ROOT/'.local/owner-password.txt')
    p.add_argument('--output',type=Path,required=True);args=p.parse_args()
    reports=json.loads(args.input.read_text(encoding='utf-8')) if args.input else fetch(args)
    if isinstance(reports,dict):reports=[reports]
    result=compare(reports)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'compared_days':len(result['rows']),'input_accepted_points':sum(r['input_accepted_points'] for r in result['rows']),
                      'raw_coordinates_included':False,'output':str(args.output)},ensure_ascii=True))


if __name__=='__main__':
    try:main()
    except Exception as error:
        print('Replay did not complete: '+type(error).__name__,file=sys.stderr)
        raise SystemExit(1)
