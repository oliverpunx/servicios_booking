"""Pruebas del portal: seguridad (OWASP), permisos, lectura de logs, incidencias y documentación.

Ejecutar:  .venv\\Scripts\\python.exe manage.py test monitor
"""
import json
import shutil
import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from monitor.models import AuditEvent, Incident
from monitor.services import ingest
from monitor.services.docs import render

API_LOG = """2026-12-17 10:20:02,100 INFO pid=1 ganz_api BL pendientes leídos slug=consulta-bl filas=2 columnas=[]
2026-12-17 10:20:02,200 WARNING pid=1 ganz_api BL no enviado booking=BKECGYE0044924 proveedor=TRANSOCEANICA status=422 detalle=containers no es un JSON válido: Expecting property name (carácter 141), después del campo "peso_bruto"
2026-12-17 10:20:03,000 WARNING pid=1 ganz_api BL rechazado booking=GYEA57396200 proveedor=BLUE PACIFIC status=409 proveedor_status=409
2026-12-17 10:20:04,000 ERROR pid=1 ganz_api Error de conexión con Blue Pacific method=GET path=/public/integrations/orders/X1
Traceback (most recent call last):
  File "x.py", line 1, in <module>
httpx.ConnectError: certificado de raíz no compatible
2026-12-17 10:20:05,000 WARNING pid=1 ganz_api DB Gateway rechazó solicitud status=400 code=DB_ERROR path=/queries/consulta-bl/run request_id=abc123 mensaje=La operación no pudo completarse.
2026-12-17 10:20:06,000 INFO pid=1 ganz_api Token Bearer abcdefghijklmnopqrstuvwxyz0123 ak_secretokey123 visto
"""
SYNC_BL = """2026-12-17 10:25:02 INICIO http://127.0.0.1:8077
2026-12-17 10:25:02 ERROR no se pudo ejecutar la creacion de BL: {"detail":"Credenciales de API inválidas"}
"""
README = "# API\n\n## Instalación\n\nTexto <script>alert(1)</script> y [mal](javascript:alert(1)).\n\n### Detalle\n\nok\n"


class PortalTestBase(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.api_dir = Path(tempfile.mkdtemp())
        (cls.api_dir / "logs").mkdir()
        (cls.api_dir / "data" / "ganz-bl").mkdir(parents=True)
        (cls.api_dir / "logs" / "api-ganz.log").write_text(API_LOG, encoding="utf-8")
        (cls.api_dir / "logs" / "sync-bl.log").write_text(SYNC_BL, encoding="utf-8")
        (cls.api_dir / "README.md").write_text(README, encoding="utf-8")
        backup = {"execution": {"endpoint": "bl/sync-pending"},
                  "bls": [{"booking": "GYEA1", "proveedor": "BLUE PACIFIC", "action": "created",
                           "sent_bl": {"Booking": "GYEA1"}, "result": {"status": "ok"},
                           "bluepacific_calls": [{"method": "POST", "request_headers": {"Authorization": "Bearer realsecret123456"}}]}]}
        (cls.api_dir / "data" / "ganz-bl" / "2026-12-17_102002.json").write_text(json.dumps(backup), encoding="utf-8")
        (cls.api_dir.parent / "secreto.txt").write_text("NO", encoding="utf-8")
        cls._override = override_settings(API_DIR=cls.api_dir)
        cls._override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._override.disable()
        shutil.rmtree(cls.api_dir, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        call_command("crear_roles", verbosity=0)
        User = get_user_model()
        self.pw = "Clave-Segura-2026!"
        self.lector = User.objects.create_user("lector", password=self.pw)
        self.lector.groups.add(Group.objects.get(name="Lector"))
        self.operador = User.objects.create_user("operador", password=self.pw)
        self.operador.groups.add(Group.objects.get(name="Operador"))
        self.staff = User.objects.create_user("staff", password=self.pw, is_staff=True)
        self.admin = User.objects.create_superuser("admin", password=self.pw)


class SecurityTests(PortalTestBase):
    def test_login_required_everywhere(self):
        for name in ("monitor:dashboard", "monitor:logs", "monitor:incident_list", "monitor:backup_index",
                     "monitor:doc_index"):
            r = self.client.get(reverse(name))
            self.assertEqual(r.status_code, 302, name)
            self.assertIn(reverse("monitor:login"), r["Location"])

    def test_security_headers(self):
        r = self.client.get(reverse("monitor:login"))
        self.assertIn("default-src 'none'", r["Content-Security-Policy"])
        self.assertNotIn("script-src", r["Content-Security-Policy"])  # el portal no permite scripts
        self.assertEqual(r["X-Frame-Options"], "DENY")
        self.assertEqual(r["X-Content-Type-Options"], "nosniff")
        self.assertEqual(r["Cache-Control"], "no-store")
        self.assertEqual(r["Referrer-Policy"], "same-origin")  # "no-referrer" provoca Origin: null y rompe CSRF
        self.assertNotContains(r, 'name="referrer"')

    def test_lockout_after_failures_with_generic_message(self):
        url = reverse("monitor:login")
        for _ in range(5):
            r = self.client.post(url, {"username": "lector", "password": "mala"})
        self.assertContains(r, "acceso bloqueado temporalmente")
        r = self.client.post(url, {"username": "lector", "password": self.pw})  # correcta, pero bloqueado
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.wsgi_request.user.is_authenticated)
        self.assertTrue(AuditEvent.objects.filter(action="bloqueo", username="lector").exists())

    def test_unlock_command(self):
        url = reverse("monitor:login")
        for _ in range(5):
            self.client.post(url, {"username": "lector", "password": "mala"})

        from io import StringIO
        call_command("desbloquear_usuario", "lector", stdout=StringIO())
        r = self.client.post(url, {"username": "lector", "password": self.pw})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(AuditEvent.objects.filter(action="desbloqueo").exists())

    def test_login_ok_and_logout_only_post(self):
        r = self.client.post(reverse("monitor:login"), {"username": "lector", "password": self.pw})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.client.get(reverse("monitor:logout")).status_code, 405)
        self.assertEqual(self.client.post(reverse("monitor:logout")).status_code, 302)

    def test_admin_only_superuser(self):
        from django.conf import settings
        self.client.force_login(self.staff)
        r = self.client.get("/" + settings.ADMIN_PATH)
        self.assertNotEqual(r.status_code, 200)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get("/" + settings.ADMIN_PATH).status_code, 200)

    def test_csrf_enforced(self):
        from django.test import Client
        c = Client(enforce_csrf_checks=True)
        c.force_login(self.operador)
        self.assertEqual(c.post(reverse("monitor:sync_now")).status_code, 403)


class PermissionTests(PortalTestBase):
    def test_lector_cannot_see_backups_or_edit(self):
        call_command("sincronizar_incidencias", verbosity=0)
        inc = Incident.objects.first()
        self.client.force_login(self.lector)
        self.assertEqual(self.client.get(reverse("monitor:backup_index")).status_code, 403)
        self.assertEqual(self.client.post(reverse("monitor:incident_update", args=[inc.pk]),
                                          {"status": "resuelta"}).status_code, 403)
        self.assertEqual(self.client.get(reverse("monitor:incident_detail", args=[inc.pk])).status_code, 200)

    def test_operador_edits_with_history_and_audit(self):
        call_command("sincronizar_incidencias", verbosity=0)
        inc = Incident.objects.filter(booking="BKECGYE0044924").first()
        self.client.force_login(self.operador)
        r = self.client.post(reverse("monitor:incident_update", args=[inc.pk]),
                             {"status": "en_revision", "assigned_to": self.operador.pk, "note": "Revisando el SQL"})
        self.assertEqual(r.status_code, 302)
        inc.refresh_from_db()
        self.assertEqual(inc.status, "en_revision")
        self.assertEqual(inc.assigned_to, self.operador)
        self.assertTrue(inc.events.filter(description__startswith="Estado").exists())
        self.assertTrue(inc.notes.filter(text="Revisando el SQL").exists())
        self.assertTrue(AuditEvent.objects.filter(action="incidencia", username="operador").exists())


class FileAccessTests(PortalTestBase):
    def test_backup_path_traversal_blocked(self):
        self.client.force_login(self.operador)
        for name in ("..%2F..%2Fsecreto.txt", "....json", "2026-12-17_102002.json%00", "secreto.txt"):
            r = self.client.get(f"/respaldos/ganz-bl/{name}/")
            self.assertEqual(r.status_code, 404, name)
        self.assertEqual(self.client.get("/respaldos/otra-carpeta/2026-12-17_102002.json/").status_code, 404)

    def test_backup_masks_secrets_and_audits(self):
        self.client.force_login(self.operador)
        r = self.client.get(reverse("monitor:backup_item", args=["ganz-bl", "2026-12-17_102002.json", 0]))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "realsecret123456")
        self.assertTrue(AuditEvent.objects.filter(action="ver_respaldo").exists())

    def test_log_viewer_whitelist_and_masking(self):
        self.client.force_login(self.lector)
        r = self.client.get(reverse("monitor:logs"), {"archivo": "../../secreto"})
        self.assertEqual(r.status_code, 200)  # filtro inválido: se muestra el log por defecto, nunca otro archivo
        self.assertNotContains(r, "NO\n")
        r = self.client.get(reverse("monitor:logs"), {"archivo": "api"})
        self.assertContains(r, "BKECGYE0044924")
        self.assertNotContains(r, "abcdefghijklmnopqrstuvwxyz0123")
        self.assertNotContains(r, "ak_secretokey123")
        self.assertContains(r, "httpx.ConnectError")  # traza agrupada con su entrada

    def test_log_filters(self):
        self.client.force_login(self.lector)
        r = self.client.get(reverse("monitor:logs"), {"archivo": "api", "nivel": "ERROR"})
        self.assertContains(r, "Error de conexión con Blue Pacific")
        self.assertNotContains(r, "BL rechazado booking")
        r = self.client.get(reverse("monitor:logs"), {"archivo": "api", "booking": "GYEA57396200"})
        self.assertContains(r, "BL rechazado booking=GYEA57396200")
        self.assertNotContains(r, "BKECGYE0044924")


class IngestTests(PortalTestBase):
    def test_classification(self):
        stats = ingest.synchronize()
        self.assertEqual(stats["errors"], [])
        cats = {(i.provider, i.booking, i.category) for i in Incident.objects.all()}
        self.assertIn(("TRANSOCEANICA", "BKECGYE0044924", "json_invalido"), cats)
        self.assertIn(("BLUE PACIFIC", "GYEA57396200", "rechazo_proveedor"), cats)
        self.assertIn(("BLUE PACIFIC", "", "conexion"), cats)
        self.assertIn(("DB GATEWAY", "", "db_gateway"), cats)
        self.assertIn(("SCRIPT sync-bl", "", "script"), cats)
        conn = Incident.objects.get(category="conexion")
        self.assertIn("certificado de raíz", conn.last_detail)

    def test_incremental_auto_resolve_and_reopen(self):
        ingest.synchronize()
        self.assertEqual(ingest.synchronize()["problems"], 0)  # no repite líneas ya leídas
        log = self.api_dir / "logs" / "api-ganz.log"
        with log.open("a", encoding="utf-8") as fh:
            fh.write("2026-12-17 11:00:00,000 INFO pid=1 ganz_api BL confirmado booking=BKECGYE0044924 "
                     "proveedor=TRANSOCEANICA accion=created slug=confirma-bl gateway_request_id=x\n")
        self.assertEqual(ingest.synchronize()["resolved"], 1)
        inc = Incident.objects.get(booking="BKECGYE0044924")
        self.assertEqual(inc.status, "resuelta")
        self.assertTrue(inc.auto_resolved)
        with log.open("a", encoding="utf-8") as fh:
            fh.write("2026-12-17 12:00:00,000 WARNING pid=1 ganz_api BL no enviado booking=BKECGYE0044924 "
                     "proveedor=TRANSOCEANICA status=422 detalle=containers no es un JSON válido: x\n")
        ingest.synchronize()
        inc.refresh_from_db()
        self.assertEqual(inc.status, "abierta")
        self.assertTrue(inc.events.filter(description__startswith="Reabierta").exists())

    def test_rotation_is_handled(self):
        ingest.synchronize()
        log = self.api_dir / "logs" / "api-ganz.log"
        with log.open("a", encoding="utf-8") as fh:
            fh.write("2026-12-17 13:00:00,000 WARNING pid=1 ganz_api BL rechazado booking=ROT1 proveedor=BLUE PACIFIC "
                     "status=409 proveedor_status=409\n")
        log.rename(log.with_name("api-ganz.log.1"))
        log.write_text("2026-12-17 13:05:00,000 WARNING pid=1 ganz_api BL rechazado booking=ROT2 proveedor=BLUE PACIFIC "
                       "status=409 proveedor_status=409\n", encoding="utf-8")
        ingest.synchronize()
        self.assertTrue(Incident.objects.filter(booking="ROT1").exists())  # lo que quedó en el archivo rotado
        self.assertTrue(Incident.objects.filter(booking="ROT2").exists())  # el archivo nuevo


class DocsTests(PortalTestBase):
    def test_markdown_does_not_execute_html(self):
        html, toc = render(README)
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn('href="javascript:', html)
        self.assertEqual([t[2] for t in toc], ["Instalación", "Detalle"])

    def test_doc_pages(self):
        self.client.force_login(self.lector)
        self.assertContains(self.client.get(reverse("monitor:doc_index")), "README")
        r = self.client.get(reverse("monitor:doc_view", args=["readme"]))
        self.assertContains(r, 'id="instalación"')
        self.assertEqual(self.client.get(reverse("monitor:doc_view", args=["no-existe"])).status_code, 404)

    def test_dashboard_renders(self):
        ingest.synchronize()
        self.client.force_login(self.operador)
        r = self.client.get(reverse("monitor:dashboard"))
        self.assertContains(r, "Tareas programadas")
        self.assertContains(r, "No responde")  # en la prueba no hay API escuchando
        self.assertContains(r, "falló")  # sync-bl.ps1 no pudo llamar a la API
