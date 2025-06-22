# main.py
# -*- coding: utf-8 -*-

import os
from flask import Flask, render_template, request, redirect, url_for, session, abort
from google.oauth2 import client
from google.auth.transport import requests as google_requests
from youtube_transcript_api import YouTubeTranscriptApi, NoTranscriptFound, TranscriptsDisabled
import vertexai
from vertexai.generative_models import GenerativeModel, Part

# --- 初期設定 -----------------------------------------------------------------

# Flaskアプリケーションのインスタンス化
app = Flask(__name__)
# セッション情報を暗号化するためのキー。デプロイ前に必ず変更してください。
app.secret_key = os.environ.get('FLASK_SECRET_KEY', 'your-very-secret-key')

# Google CloudプロジェクトとVertex AIの初期化
PROJECT_ID = os.environ.get('GCP_PROJECT')
LOCATION = "asia-northeast1"  # 例: 東京リージョン
vertexai.init(project=PROJECT_ID, location=LOCATION)

# 認証情報 (環境変数から取得)
# これらの値は後述する手順で取得し、app.yamlに設定します。
GOOGLE_CLIENT_ID = os.environ.get('GOOGLE_CLIENT_ID')
GOOGLE_CLIENT_SECRET = os.environ.get('GOOGLE_CLIENT_SECRET')
# このメールアドレスを持つユーザーのみがアプリを利用できます。
AUTHORIZED_EMAIL = os.environ.get('AUTHORIZED_EMAIL')

# OAuth 2.0設定
CLIENT_SECRETS_FILE = 'client_secrets.json'
SCOPES = ['https://www.googleapis.com/auth/userinfo.email', 'https://www.googleapis.com/auth/userinfo.profile', 'openid']

# --- 認証関連の処理 -----------------------------------------------------------

@app.before_request
def before_request_func():
    """
    リクエストの前に認証状態をチェックする。
    ログインページとコールバック以外のアクセスで、セッションがなければログインページへリダイレクト。
    """
    if 'credentials' not in session and request.endpoint not in ['login', 'oauth2callback']:
        return redirect(url_for('login'))
    if 'credentials' in session:
        # 許可されたユーザーかメールアドレスで確認
        user_info = session.get('user_info', {})
        if user_info.get('email') != AUTHORIZED_EMAIL:
            session.clear() # 不正なユーザーのセッションはクリア
            abort(403, "Forbidden: You are not an authorized user.")

@app.route('/login')
def login():
    """ログインページを表示し、Googleへの認証リクエストを開始する。"""
    # client_secrets.jsonを一時的に生成
    client_config = {
        "web": {
            "client_id": GOOGLE_CLIENT_ID,
            "project_id": PROJECT_ID,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "auth_provider_x509_cert_url": "https://www.googleapis.com/oauth2/v1/certs",
            "client_secret": GOOGLE_CLIENT_SECRET,
            "redirect_uris": [request.url_root.rstrip('/') + url_for('oauth2callback')]
        }
    }
    
    flow = client.OAuth2WebServerFlow(
        client_id=client_config['web']['client_id'],
        client_secret=client_config['web']['client_secret'],
        scope=SCOPES,
        redirect_uri=client_config['web']['redirect_uris'][0]
    )
    authorization_url, _ = flow.authorization_url(prompt='select_account')
    return redirect(authorization_url)

@app.route('/oauth2callback')
def oauth2callback():
    """Googleからのコールバックを処理し、認証情報をセッションに保存する。"""
    # 認証フローを再構築
    client_config = {
        "web": {
            "client_id": GOOGLE_CLIENT_ID,
            "client_secret": GOOGLE_CLIENT_SECRET,
            "redirect_uris": [request.url_root.rstrip('/') + url_for('oauth2callback')]
        }
    }
    flow = client.OAuth2WebServerFlow(
        client_id=client_config['web']['client_id'],
        client_secret=client_config['web']['client_secret'],
        scope=SCOPES,
        redirect_uri=client_config['web']['redirect_uris'][0]
    )

    # 認可コードを取得して認証情報を交換
    code = request.args.get('code')
    if not code:
        return 'Authorization code not found.', 400
    
    try:
        credentials = flow.step2_exchange(code)
    except Exception as e:
        return f"Failed to exchange authorization code: {e}", 400
    
    # ユーザー情報を取得
    user_info = get_user_info(credentials)
    
    # 許可されたユーザーかチェック
    if user_info.get('email') != AUTHORIZED_EMAIL:
        return abort(403, "Forbidden: You are not an authorized user.")
    
    # セッションに保存
    session['credentials'] = credentials_to_dict(credentials)
    session['user_info'] = user_info

    return redirect(url_for('index'))

@app.route('/logout')
def logout():
    """セッションをクリアしてログアウトする。"""
    session.clear()
    return redirect(url_for('login'))

# --- メイン機能 ---------------------------------------------------------------

@app.route('/', methods=['GET', 'POST'])
def index():
    """メインページ。URL入力フォームと結果表示。"""
    if request.method == 'POST':
        youtube_url = request.form.get('youtube_url')
        if youtube_url:
            try:
                # 1. YouTubeの字幕を取得
                transcript_text = get_transcript_from_url(youtube_url)
                
                # 2. Geminiで要約を生成
                summary = summarize_text_with_gemini(transcript_text)
                
                # 3. 結果をテンプレートに渡す
                return render_template('index.html', 
                                       summary=summary, 
                                       transcript=transcript_text,
                                       youtube_url=youtube_url,
                                       user_info=session.get('user_info'))
            except Exception as e:
                error_message = f"エラーが発生しました: {e}"
                return render_template('index.html', 
                                       error=error_message, 
                                       youtube_url=youtube_url,
                                       user_info=session.get('user_info'))

    return render_template('index.html', user_info=session.get('user_info'))

# --- ヘルパー関数 -------------------------------------------------------------

def get_user_info(credentials):
    """認証情報からユーザー情報を取得する。"""
    request_session = google_requests.Request()
    id_info = client.verify_id_token(
        credentials.id_token, GOOGLE_CLIENT_ID, request=request_session
    )
    return id_info

def credentials_to_dict(credentials):
    """認証情報オブジェクトを辞書に変換する。"""
    return {
        'token': credentials.token,
        'refresh_token': credentials.refresh_token,
        'token_uri': credentials.token_uri,
        'client_id': credentials.client_id,
        'client_secret': credentials.client_secret,
        'scopes': credentials.scopes
    }

def get_video_id_from_url(url):
    """YouTubeのURLからビデオIDを抽出する。"""
    from urllib.parse import urlparse, parse_qs
    if 'youtu.be' in url:
        return urlparse(url).path[1:]
    if 'youtube.com' in url:
        query = urlparse(url).query
        params = parse_qs(query)
        return params.get('v', [None])[0]
    return None

def get_transcript_from_url(youtube_url):
    """URLからビデオIDを取得し、字幕をテキストとして連結して返す。"""
    video_id = get_video_id_from_url(youtube_url)
    if not video_id:
        raise ValueError("無効なYouTube URLです。")
    
    try:
        # 日本語字幕を優先し、なければ英語を取得
        transcript_list = YouTubeTranscriptApi.get_transcript(video_id, languages=['ja', 'en'])
        
        full_transcript = " ".join([item['text'] for item in transcript_list])
        return full_transcript
    except NoTranscriptFound:
        raise RuntimeError("この動画には利用可能な字幕が見つかりませんでした。")
    except TranscriptsDisabled:
        raise RuntimeError("この動画では字幕が無効になっています。")

def summarize_text_with_gemini(text_to_summarize):
    """Gemini APIを使用してテキストを要約する。"""
    model = GenerativeModel("gemini-1.5-flash-001")
    
    prompt = f"""以下のYouTube動画の字幕を、重要なポイントを箇条書きで3〜5点にまとめてください。

### 字幕
{text_to_summarize}

### 要約
"""
    
    response = model.generate_content(prompt)
    return response.text

if __name__ == '__main__':
    # 開発環境での実行用
    app.run(host='127.0.0.1', port=8080, debug=True)
```

<br>


```yaml
# app.yaml
# App Engine for Python 3 の設定ファイル

runtime: python311  # 使用するPythonのバージョン

# エントリーポイント: Gunicornを使用してFlaskアプリを起動
entrypoint: gunicorn -b :$PORT main:app

# 環境変数:
# ここに設定した値は、main.py内で os.environ.get() を使して取得できます。
# デプロイする前に、必ずご自身の値に書き換えてください。
env_variables:
  # Flaskのセッションを安全に保つためのキー (任意の長い文字列に変更してください)
  FLASK_SECRET_KEY: 'your-production-secret-key-change-me'
  
  # Google CloudプロジェクトID
  GCP_PROJECT: 'project-topgun-001' # あなたのプロジェクトID
  
  # Google OAuth 2.0 クライアント情報
  GOOGLE_CLIENT_ID: 'YOUR_GOOGLE_CLIENT_ID' # 作成したクライアントID
  GOOGLE_CLIENT_SECRET: 'YOUR_GOOGLE_CLIENT_SECRET' # 作成したクライアントシークレット
  
  # このアプリケーションの利用を許可するGoogleアカウントのメールアドレス
  AUTHORIZED_EMAIL: 'your-email@gmail.com' # あなたのGoogleアカウント
```

<br>


```text
# requirements.txt
# アプリケーションが必要とするPythonライブラリ

Flask>=2.0
gunicorn>=20.0
google-api-python-client
google-auth-httplib2
google-auth-oauthlib
youtube-transcript-api
google-cloud-aiplatform # Vertex AI (Gemini) SDK
```

<br>


```html
<!DOCTYPE html>
<html lang="ja">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>YouTube動画要約アプリ</title>
    <style>
        body { font-family: sans-serif; line-height: 1.6; margin: 2em; background-color: #f4f4f4; }
        .container { max-width: 800px; margin: auto; background: white; padding: 2em; border-radius: 8px; box-shadow: 0 0 10px rgba(0,0,0,0.1); }
        .header { display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #ddd; padding-bottom: 1em; margin-bottom: 1em;}
        .user-info { font-size: 0.9em; color: #555; }
        .logout-btn { background: #e74c3c; color: white; border: none; padding: 0.5em 1em; border-radius: 5px; text-decoration: none; cursor: pointer; }
        h1 { color: #333; }
        form { margin-bottom: 2em; }
        input[type="url"] { width: 100%; padding: 0.8em; border-radius: 4px; border: 1px solid #ccc; box-sizing: border-box; }
        input[type="submit"] { display: block; width: 100%; padding: 0.8em; margin-top: 1em; background: #3498db; color: white; border: none; border-radius: 4px; font-size: 1.1em; cursor: pointer; }
        .result { background: #eaf6ff; padding: 1.5em; border-radius: 5px; }
        .error { background: #fbeaea; color: #c0392b; padding: 1.5em; border-radius: 5px; }
        h2 { margin-top: 0; }
        pre { white-space: pre-wrap; word-wrap: break-word; background: #eee; padding: 1em; border-radius: 4px; }
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <h1>YouTube動画要約アプリ</h1>
            {% if user_info %}
            <div class="user-info">
                ログイン中: {{ user_info.email }}
                <a href="{{ url_for('logout') }}" class="logout-btn">ログアウト</a>
            </div>
            {% endif %}
        </div>
        
        <form action="/" method="post">
            <label for="youtube_url">YouTube動画のURLを入力してください:</label>
            <input type="url" id="youtube_url" name="youtube_url" value="{{ youtube_url or '' }}" required>
            <input type="submit" value="要約を作成">
        </form>

        {% if error %}
        <div class="error">
            <h2>エラー</h2>
            <p>{{ error }}</p>
        </div>
        {% endif %}

        {% if summary %}
        <div class="result">
            <h2>要約結果</h2>
            <p>{{ summary | safe }}</p>
        </div>
        {% endif %}

        {% if transcript %}
        <div class="transcript-section" style="margin-top: 2em;">
            <h2>取得した字幕</h2>
            <pre>{{ transcript }}</pre>
        </div>
        {% endif %}

    </div>
</body>
</html>
```

<br>


```html
<!DOCTYPE html>
<html lang="ja">
<head>
    <meta charset="UTF-8">
    <title>ログイン</title>
    <style>
        body { display: flex; justify-content: center; align-items: center; height: 100vh; font-family: sans-serif; background-color: #f4f4f4; }
        .login-box { text-align: center; background: white; padding: 3em; border-radius: 8px; box-shadow: 0 0 10px rgba(0,0,0,0.1); }
        .login-btn { display: inline-block; background: #4285F4; color: white; padding: 12px 24px; border-radius: 5px; text-decoration: none; font-weight: bold; }
    </style>
</head>
<body>
    <div class="login-box">
        <h1>YouTube動画要約アプリ</h1>
        <p>Googleアカウントでログインしてください。</p>
        <a href="{{ url_for('login') }}" class="login-btn">Googleでログイン</a>
    </div>
</body>
</html>
