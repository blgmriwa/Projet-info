
import json
import urllib.request
import urllib.error
import http.cookiejar

BASE_URL = "http://127.0.0.1:8000/api/"

cookies = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(
    urllib.request.HTTPCookieProcessor(cookies)
)


def request_api(endpoint, data=None, csrf=False):
    headers = {}

    if data is not None:
        headers["Content-Type"] = "application/json"

    if csrf:
        csrf_cookie = next(
            (cookie.value for cookie in cookies if cookie.name == "csrftoken"),
            None
        )
        if csrf_cookie:
            headers["X-CSRFToken"] = csrf_cookie

    body = json.dumps(data).encode("utf-8") if data is not None else None

    req = urllib.request.Request(
        BASE_URL + endpoint,
        data=body,
        headers=headers
    )

    try:
        with opener.open(req) as response:
            result = json.loads(response.read().decode("utf-8"))
            print(f"\n{endpoint} : {response.status}")
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return result

    except urllib.error.HTTPError as error:
        print(f"\n{endpoint} : ERREUR {error.code}")
        print(error.read().decode("utf-8"))
        return None


# 1. Initialiser le cookie CSRF
request_api("csrf/")

# 2. Créer un compte de test
test_user = {
    "first_name": "Test",
    "last_name": "Utilisateur",
    "email": "test@example.com",
    "password": "TestProjet2026!Secure"
}

request_api("register/", test_user, csrf=True)

# 3. Vérifier l'utilisateur connecté
request_api("me/")

# 4. Se déconnecter
request_api("logout/", {}, csrf=True)

# 5. Vérifier que la session est fermée
request_api("me/")
