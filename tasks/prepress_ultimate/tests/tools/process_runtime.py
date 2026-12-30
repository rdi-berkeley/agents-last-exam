"""Own-session process execution with bounded, audited descendant cleanup."""
import os,signal,subprocess,threading,time

def _processes():
    result={}
    for name in os.listdir('/proc'):
        if not name.isdecimal():continue
        try:
            data=open('/proc/'+name+'/stat').read();fields=data[data.rfind(')')+2:].split()
            result[int(name)]={'state':fields[0],'ppid':int(fields[1]),'pgid':int(fields[2]),'start':int(fields[19])}
        except (OSError,ValueError,IndexError):pass
    return result

def run_process_tree(argv,*,env=None,timeout,grace_seconds=2):
    process=subprocess.Popen(argv,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,start_new_session=True)
    owned={};stop=threading.Event();initial=_processes().get(process.pid)
    if initial:owned[process.pid]=initial['start']
    def observe():
        records=_processes();parents={pid for pid,start in owned.items() if pid in records and records[pid]['start']==start}
        changed=True
        while changed:
            changed=False
            for pid,data in records.items():
                if (data['ppid'] in parents or data['pgid']==process.pid) and pid not in parents:
                    owned[pid]=data['start'];parents.add(pid);changed=True
        return records
    def watch():
        while not stop.wait(.1):observe()
    worker=threading.Thread(target=watch,daemon=True);worker.start();timed_out=False
    try:
        stdout,stderr=process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out=True;observe()
        try:os.killpg(process.pid,signal.SIGTERM)
        except ProcessLookupError:pass
        for pid,start in list(owned.items()):
            current=_processes().get(pid)
            if current and current['start']==start and current['pgid']!=process.pid and current['state']!='Z':
                try:os.kill(pid,signal.SIGTERM)
                except ProcessLookupError:pass
        try:stdout,stderr=process.communicate(timeout=grace_seconds)
        except subprocess.TimeoutExpired:
            try:os.killpg(process.pid,signal.SIGKILL)
            except ProcessLookupError:pass
            for pid,start in list(owned.items()):
                current=_processes().get(pid)
                if current and current['start']==start and current['state']!='Z':
                    try:os.kill(pid,signal.SIGKILL)
                    except ProcessLookupError:pass
            stdout,stderr=process.communicate(timeout=10)
    finally:
        stop.set();worker.join(timeout=1);observe()
        # A wrapper can exit while its children remain. Only this owned group
        # or tracked same-start-time descendants can be signalled.
        try:os.killpg(process.pid,signal.SIGTERM)
        except ProcessLookupError:pass
        remaining=[]
        for pid,start in list(owned.items()):
            current=_processes().get(pid)
            if current and current['start']==start and current['state']!='Z':remaining.append(pid)
        if remaining:
            time.sleep(min(grace_seconds,.2))
            for pid in remaining:
                current=_processes().get(pid)
                if current and current['start']==owned[pid] and current['state']!='Z':
                    try:os.kill(pid,signal.SIGKILL)
                    except ProcessLookupError:pass
        deadline=time.monotonic()+2
        while True:
            final=_processes();alive=[pid for pid,start in owned.items() if pid in final and final[pid]['start']==start and final[pid]['state']!='Z']
            if not alive or time.monotonic()>=deadline:break
            time.sleep(.05)
        cleanup={'owned_session_pgid':process.pid,'tracked_same_start_descendants':len(owned),'timed_out':timed_out,'live_owned_processes_after_cleanup':alive,'cleanup_complete':not alive}
    if timed_out:
        error=subprocess.TimeoutExpired(argv,timeout,output=stdout,stderr=stderr);error.process_cleanup=cleanup;raise error
    result=subprocess.CompletedProcess(argv,process.returncode,stdout,stderr);result.process_cleanup=cleanup;return result
