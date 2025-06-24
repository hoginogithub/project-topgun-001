# main.py
# -*- coding: utf-8 -*-

import os
from flask import Flask, render_template, request, redirect, url_for, session, abort
from google_auth_oauthlib.flow import Flow
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
from youtube_transcript_api import YouTubeTranscriptApi, NoTranscriptFound, TranscriptsDisabled
import vertexai
from vertexai.generative_models import GenerativeModel, Part
from dotenv import load_dotenv # .envファイルを読み込むために追加

# --- 初期設定 -----------------------------------------------------------------

# .envファイルから環境変数を読み込む (ローカル開発用)
# App Engine環境では.envファイルはないため、この行は何もせずにスキップされる
load_dotenv()

# Flaskアプリケーションのインスタンス化
app = Flask(__name__)
# セッション情報を暗号化するためのキー。デプロイ前に必ず変更してください。
app.secret_key = os.environ.get('FLASK_SECRET_KEY', 'your-very-secret-key')

# Google CloudプロジェクトとVertex AIの初期化
PROJECT_ID = os.environ.get('GCP_PROJECT')
LOCATION = "asia-northeast1"  # 例: 東京リージョン
vertexai.init(project=PROJECT_ID, location=LOCATION)

# 認証情報 (環境変数から取得)
# ローカルでは.envから、App Engineではapp.yamlから読み込まれる
GOOGLE_CLIENT_ID = os.environ.get('GOOGLE_CLIENT_ID')
GOOGLE_CLIENT_SECRET = os.environ.get('GOOGLE_CLIENT_SECRET')
# このメールアドレスを持つユーザーのみがアプリを利用できます。
AUTHORIZED_EMAIL = os.environ.get('AUTHORIZED_EMAIL')

# OAuth 2.0設定
SCOPES = ['https://www.googleapis.com/auth/userinfo.email', 'https://www.googleapis.com/auth/userinfo.profile', 'openid']

# --- ヘルパー関数（認証関連で共通利用） -----------------------------------------

def create_client_config():
    """OAuth2のclient_configを統一形式で作成する"""
    return {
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
    client_config = create_client_config()
    
    # --- デバッグ情報（必要に応じて削除） ---
    print(f"--- Debug: login function ---")
    print(f"GOOGLE_CLIENT_ID: {GOOGLE_CLIENT_ID}")
    print(f"GOOGLE_CLIENT_SECRET: {GOOGLE_CLIENT_SECRET[:5]}***** (first 5 chars for security)") 
    print(f"PROJECT_ID: {PROJECT_ID}")
    print(f"Redirect URI configured: {client_config['web']['redirect_uris'][0]}")
    print(f"Debug: client_config = {client_config}")
    # --- デバッグ情報終了 ---

    flow = Flow.from_client_config(
        client_config,
        scopes=SCOPES,
        redirect_uri=client_config['web']['redirect_uris'][0]
    )
    
    authorization_url, _ = flow.authorization_url(prompt='select_account')
    return redirect(authorization_url)

@app.route('/oauth2callback')
def oauth2callback():
    """Googleからのコールバックを処理し、認証情報をセッションに保存する。"""
    # 統一されたclient_config形式を使用
    client_config = create_client_config()
    
    flow = Flow.from_client_config(
        client_config,
        scopes=SCOPES,
        redirect_uri=client_config['web']['redirect_uris'][0]
    )

    # 認可コードを取得して認証情報を交換
    code = request.args.get('code')
    print(f"Received authorization code: {code[:10]}...")  # セキュリティのため一部のみ表示
    
    if not code:
        return 'Authorization code not found.', 400
    
    try:
        # 認証コードをトークンに交換
        flow.fetch_token(code=code)
        credentials = flow.credentials
        
        # ユーザー情報を取得
        user_info = get_user_info(credentials)
        
        # 許可されたユーザーかチェック
        if user_info.get('email') != AUTHORIZED_EMAIL:
            return abort(403, "Forbidden: You are not an authorized user.")
        
        # セッションに保存
        session['credentials'] = credentials_to_dict(credentials)
        session['user_info'] = user_info
        
        print(f"Authentication successful for user: {user_info.get('email')}")
        return redirect(url_for('index'))
        
    except Exception as e:
        print(f"OAuth2 error: {e}")
        return f"認証エラーが発生しました: {e}", 400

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
    try:
        id_info = id_token.verify_oauth2_token(
            credentials.id_token, 
            google_requests.Request(), 
            GOOGLE_CLIENT_ID
        )
        return id_info
    except Exception as e:
        print(f"Failed to get user info: {e}")
        raise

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
    elif 'youtube.com' in url:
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
    except Exception as e:
        raise RuntimeError(f"字幕取得中にエラーが発生しました: {e}")

def summarize_text_with_gemini(text_to_summarize):
    """Gemini APIを使用してテキストを要約する。"""
    try:
        model = GenerativeModel("gemini-1.5-flash-001")
        
        prompt = f"""以下のYouTube動画の字幕を、重要なポイントを箇条書きで3〜5点にまとめてください。

### 字幕
{text_to_summarize}

### 要約
"""
        
        response = model.generate_content(prompt)
        return response.text
        
    except Exception as e:
        raise RuntimeError(f"AI要約中にエラーが発生しました: {e}")

if __name__ == '__main__':
    # 開発環境での実行用
    # debug=True にすると、コード変更時に自動でリロードされる
    app.run(host='127.0.0.1', port=8080, debug=True)