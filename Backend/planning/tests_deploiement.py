"""Tests des règles d'accès du site en ligne : inscription sur invitation, API fermée aux anonymes."""
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

COMPTE = {"first_name": "Test", "last_name": "Test", "email": "invite@example.com", "password": "Phrase-de-test-2026"}


class Inscription(TestCase):
    def inscrire(self, **champs):
        return self.client.post("/api/register/", {**COMPTE, **champs}, content_type="application/json").status_code

    @override_settings(DEBUG=False, INVITATION_CODE="code-test")
    def test_code_obligatoire_en_ligne(self):
        self.assertEqual(self.inscrire(), 403)
        self.assertEqual(self.inscrire(invitation_code="faux"), 403)
        self.assertEqual(self.inscrire(invitation_code=None), 403)
        self.assertFalse(get_user_model().objects.exists())
        self.assertEqual(self.inscrire(invitation_code="code-test"), 201)

    @override_settings(DEBUG=False, INVITATION_CODE="")
    def test_inscription_fermee_sans_code_configure(self):
        self.assertEqual(self.inscrire(invitation_code=""), 403)

    @override_settings(DEBUG=True, INVITATION_CODE="")
    def test_inscription_libre_en_local(self):
        self.assertEqual(self.inscrire(), 201)


class AccesAnonyme(TestCase):
    def test_toutes_les_listes_exigent_une_connexion(self):
        from .urls import router
        for prefixe, _, _ in router.registry:
            with self.subTest(prefixe):
                self.assertEqual(APIClient().get(f"/api/{prefixe}/").status_code, 403)
