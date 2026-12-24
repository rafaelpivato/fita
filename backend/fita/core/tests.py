import base64
import hashlib
import os
import re
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from django.test import Client, TransactionTestCase
from django.contrib.auth import get_user_model
from django.conf import settings
from starlette.testclient import TestClient
from . import jobs, security
from .models import Job, Token

USERNAME="rafael"
PASSWORD="correct-test-password-not-a-secret"
SETUP={"username":USERNAME,"password":PASSWORD,"password_confirmation":PASSWORD}
BASE="https://test.example.ts.net/fita/mcp"
HEADERS={"host":"test.example.ts.net","x-forwarded-host":"test.example.ts.net",
         "x-forwarded-proto":"https","x-forwarded-prefix":"/fita/mcp"}
VERIFIER="a"*64
CHALLENGE=base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")

class FoundationTests(TransactionTestCase):
    def test_web_setup_django_account_csrf(self):
        c=Client(enforce_csrf_checks=True)
        self.assertEqual(c.get("/api/status").status_code,401)
        self.assertEqual(c.post("/api/setup",SETUP,content_type="application/json").status_code,403)
        s=c.get("/api/session").json()
        self.assertFalse(s["initialized"])
        response=c.post("/api/setup",SETUP,content_type="application/json",HTTP_X_CSRFTOKEN=s["csrf"])
        self.assertEqual(response.status_code,200)
        self.assertEqual(c.get("/api/status").status_code,200)
        user=get_user_model().objects.get(username=USERNAME)
        self.assertTrue(user.check_password(PASSWORD))
        self.assertTrue(user.is_superuser)
        self.assertEqual(c.session["_auth_user_id"],str(user.pk))
        self.assertEqual(c.session["_auth_user_backend"],"django.contrib.auth.backends.ModelBackend")
        s=c.get("/api/session").json()
        self.assertEqual(c.post("/api/setup",SETUP,content_type="application/json",HTTP_X_CSRFTOKEN=s["csrf"]).status_code,409)

    def test_django_login_and_shared_workspace(self):
        User = get_user_model()
        first=User.objects.create_user(username=USERNAME,password=PASSWORD)
        second=User.objects.create_user(username="second",password=PASSWORD)
        c=Client(enforce_csrf_checks=True)
        s=c.get("/api/session").json()
        self.assertEqual(c.post("/api/setup",SETUP,content_type="application/json",HTTP_X_CSRFTOKEN=s["csrf"]).status_code,409)
        self.assertEqual(c.post("/api/login",{"username":first.username,"password":PASSWORD},content_type="application/json",HTTP_X_CSRFTOKEN=s["csrf"]).status_code,200)
        s=c.get("/api/session").json()
        self.assertEqual(s["username"],first.username)
        self.assertEqual(c.post("/api/logout",{},content_type="application/json",HTTP_X_CSRFTOKEN=s["csrf"]).status_code,200)
        self.assertEqual(c.get("/api/status").status_code,401)
        s=c.get("/api/session").json()
        self.assertEqual(c.post("/api/login",{"username":second.username,"password":PASSWORD},content_type="application/json",HTTP_X_CSRFTOKEN=s["csrf"]).status_code,200)
        self.assertEqual(c.get("/api/status").status_code,200)
        second.is_active=False
        second.save()
        self.assertEqual(c.get("/api/status").status_code,401)

    def test_rate_limit_is_per_django_account(self):
        User = get_user_model()
        User.objects.create_user(username=USERNAME,password=PASSWORD)
        other=User.objects.create_user(username="other",password=PASSWORD)
        for _ in range(5): self.assertIsNone(security.authenticate_user(USERNAME,"bad"))
        self.assertIsNone(security.authenticate_user(USERNAME,PASSWORD))
        self.assertEqual(security.authenticate_user(other.username,PASSWORD),other)

    def test_setup_rejects_weak_passwords_and_mismatch(self):
        c=Client()
        for payload in ({**SETUP,"password_confirmation":"different123456"},
                        {"username":USERNAME,"password":"123456789012","password_confirmation":"123456789012"}):
            self.assertEqual(c.post("/api/setup",payload,content_type="application/json").status_code,400)
        self.assertFalse(get_user_model().objects.exists())

    def test_worker_real_ffmpeg(self):
        j=Job.objects.create()
        jobs.process_job.call_local(str(j.pk))
        j.refresh_from_db()
        self.assertEqual(j.state,Job.State.SUCCEEDED)
        self.assertEqual(j.attempts,1)
        self.assertTrue((jobs.artifact_dir(j.pk)/"frame.png").read_bytes().startswith(b"\x89PNG"))
        jobs.process_job.call_local(str(j.pk))
        j.refresh_from_db()
        self.assertEqual(j.attempts,1)

    def test_scoped_oauth_and_mcp(self):
        from importlib import reload
        from fita import mcp_app
        app = reload(mcp_app).app  # SDK session managers are single-use per process lifespan
        user=get_user_model().objects.create_user(username=USERNAME,password=PASSWORD)
        with TestClient(app,base_url="https://test.example.ts.net",headers=HEADERS) as c:
            unauth=c.post("/",json={"jsonrpc":"2.0","id":1,"method":"initialize"})
            self.assertEqual(unauth.status_code,401)
            self.assertIn("/.well-known/oauth-protected-resource/fita/mcp",unauth.headers["www-authenticate"])
            self.assertEqual(c.get("/.well-known/oauth-protected-resource").json()["resource"],BASE)
            metadata=c.get("/.well-known/oauth-authorization-server").json()
            self.assertEqual(metadata["issuer"],BASE)
            params={"client_id":security.CLIENT,"redirect_uri":security.REDIRECT,"response_type":"code",
                    "resource":BASE,"code_challenge_method":"S256","code_challenge":CHALLENGE,"state":"test"}
            self.assertEqual(c.get("/oauth/authorize",params={**params,"redirect_uri":"https://attacker.example"}).status_code,400)
            response=c.get("/oauth/authorize",params=params)
            self.assertEqual(response.status_code,200)
            identifier=re.search(r'name="request_id" value="([^"]+)"',response.text).group(1)
            result=c.post("/oauth/approve",data={"request_id":identifier,"username":USERNAME,"password":PASSWORD},follow_redirects=False)
            self.assertEqual(result.status_code,303)
            code=parse_qs(urlsplit(result.headers["location"]).query)["code"][0]
            token_data={"client_id":security.CLIENT,"redirect_uri":security.REDIRECT,"grant_type":"authorization_code",
                        "resource":BASE,"code":code,"code_verifier":VERIFIER}
            self.assertEqual(c.post("/oauth/token",data={**token_data,"code_verifier":"b"*64}).status_code,400)
            token=c.post("/oauth/token",data=token_data).json()
            self.assertIn("access_token",token)
            self.assertEqual(c.post("/oauth/token",data=token_data).status_code,400)
            self.assertFalse(Token.objects.filter(digest=token["access_token"]).exists())
            self.assertEqual(Token.objects.get(kind="access").user,user)
            auth={"authorization":"Bearer "+token["access_token"],"accept":"application/json, text/event-stream"}
            def rpc(method,params=None):
                data={"jsonrpc":"2.0","id":1,"method":method}
                if params is not None:data["params"]=params
                response=c.post("/",json=data,headers=auth)
                self.assertEqual(response.status_code,200,response.text)
                return response.json()["result"]
            rpc("initialize",{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"test","version":"1"}})
            self.assertIn("queue_smoke_job",[x["name"] for x in rpc("tools/list")["tools"]])
            status=rpc("tools/call",{"name":"fita_status","arguments":{}})
            self.assertFalse(status.get("isError",False),status)
            queued=rpc("tools/call",{"name":"queue_smoke_job","arguments":{}})
            self.assertFalse(queued.get("isError",False),queued)
            j=Job.objects.get()
            jobs.process_job.call_local(str(j.pk))
            frame=rpc("tools/call",{"name":"get_demo_frame","arguments":{"job_id":str(j.pk)}})
            self.assertTrue(any(x["type"]=="image" and x["mimeType"]=="image/png" for x in frame["content"]),frame)
            rotated=c.post("/oauth/token",data={"client_id":security.CLIENT,"grant_type":"refresh_token",
                      "refresh_token":token["refresh_token"],"resource":BASE}).json()
            self.assertIn("access_token",rotated)
            self.assertEqual(c.post("/",json={"jsonrpc":"2.0","id":1,"method":"tools/list"},headers=auth).status_code,401)

            new_auth={**auth,"authorization":"Bearer "+rotated["access_token"]}
            self.assertEqual(c.post("/",json={"jsonrpc":"2.0","id":1,"method":"tools/list"},headers=new_auth).status_code,200)
            user.is_active=False
            user.save()
            self.assertEqual(c.post("/",json={"jsonrpc":"2.0","id":1,"method":"tools/list"},headers=new_auth).status_code,401)
            user.is_active=True
            user.save()
            user.set_password("new-strong-password-abcdef")
            user.save()
            self.assertEqual(c.post("/",json={"jsonrpc":"2.0","id":1,"method":"tools/list"},headers=new_auth).status_code,401)
            self.assertEqual(c.post("/oauth/token",data={"client_id":security.CLIENT,"grant_type":"refresh_token",
                      "refresh_token":rotated["refresh_token"],"resource":BASE}).status_code,400)
