// SPDX-License-Identifier: GPL-3.0-or-later
#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

#ifndef BUNDLE_BYTES
#define BUNDLE_BYTES 0
#define BUNDLE_SHA ""
#endif

static int run(char *const argv[]) {
    pid_t c=fork(); int x;
    if(c==0){execv(argv[0],argv);_exit(127);}
    if(c<0)return -1;
    while(waitpid(c,&x,0)<0)if(errno!=EINTR)return -1;
    return WIFEXITED(x)?WEXITSTATUS(x):-1;
}

static int verify(const char *file) {
    int f[2],st; char hash[65]={0}; size_t n=0;
    if(pipe(f)<0)return 0;
    pid_t p=fork();
    if(p==0){ close(f[0]);dup2(f[1],1);close(f[1]);execl("/usr/bin/sha256sum","sha256sum",file,(char*)0);_exit(127); }
    close(f[1]);
    if(p<0){close(f[0]);return 0;}
    while(n<64){ssize_t r=read(f[0],hash+n,64-n);if(r>0)n+=(size_t)r;else if(r==0||errno!=EINTR)break;}
    char junk[1024];while(read(f[0],junk,sizeof junk)>0){}
    close(f[0]);
    while(waitpid(p,&st,0)<0)if(errno!=EINTR)return 0;
    return WIFEXITED(st)&&WEXITSTATUS(st)==0&&n==64&&!strcmp(hash,BUNDLE_SHA);
}

int main(int argc,char **argv) {
    const char *home=getenv("HOME"),*cache=getenv("XDG_CACHE_HOME");
    char fallback[PATH_MAX], dir[PATH_MAX], archive[PATH_MAX], app[PATH_MAX];
    int a=-1,b=-1,rc=1;
    if(!home||home[0]!='/'){fputs("No home directory available.\n",stderr);return 1;}
    if(!cache||cache[0]!='/'){
        if(snprintf(fallback,sizeof fallback,"%s/.cache",home)>=(int)sizeof fallback)return 1;
        cache=fallback;
    }
    umask(077);
    if(mkdir(cache,0700)<0&&errno!=EEXIST){perror("Cannot create installer cache");return 1;}
    if(snprintf(dir,sizeof dir,"%s/pulsebench-install-XXXXXX",cache)>=(int)sizeof dir||!mkdtemp(dir)){perror("Cannot create installer folder");return 1;}
    if(snprintf(archive,sizeof archive,"%s/bundle.tar.gz",dir)>=(int)sizeof archive||
       snprintf(app,sizeof app,"%s/PulseBench",dir)>=(int)sizeof app)goto cleanup;
    a=open("/proc/self/exe",O_RDONLY);
    b=open(archive,O_WRONLY|O_CREAT|O_EXCL,0600);
    if(a<0||b<0||lseek(a,-(off_t)BUNDLE_BYTES,SEEK_END)<0){perror("Cannot open installer");goto cleanup;}
    off_t remaining=BUNDLE_BYTES;char bytes[65536];
    while(remaining>0){
        size_t chunk=remaining>(off_t)sizeof bytes?sizeof bytes:(size_t)remaining;
        ssize_t rd=read(a,bytes,chunk);
        if(rd<0&&errno==EINTR)continue;
        if(rd<=0){fputs("Incomplete installer download.\n",stderr);goto cleanup;}
        ssize_t written=0;
        while(written<rd){ssize_t w=write(b,bytes+written,(size_t)(rd-written));if(w>0)written+=w;else if(w<=0&&errno!=EINTR){perror("Installer write failed");goto cleanup;}}
        remaining-=rd;
    }
    close(a);a=-1;close(b);b=-1;
    if(!verify(archive)){fputs("Installer integrity check failed. Download it again.\n",stderr);goto cleanup;}
    char *extract[]={"/usr/bin/tar","-xzf",archive,"-C",dir,NULL};
    if(run(extract)!=0){fputs("Installer extraction failed.\n",stderr);goto cleanup;}
    char *launch[]={app,argc==2&&!strcmp(argv[1],"--self-test")?"--self-test":
        (argc==2&&!strcmp(argv[1],"--install-test")?"--install-test":
         argc==2&&!strcmp(argv[1],"--install-ui-test")?"--install-ui-test":"--install"),NULL};
    rc=run(launch);if(rc<0)rc=1;
cleanup:
    if(a>=0)close(a);
    if(b>=0)close(b);
    char *remove_dir[]={"/usr/bin/rm","-rf","--",dir,NULL};
    run(remove_dir);
    return rc;
}
