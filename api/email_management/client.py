import imaplib
import smtplib
import email
import html
import re
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.header import decode_header
import base64
from typing import List, Dict, Any, Optional

DEFAULT_SOCKET_TIMEOUT = 15

def decode_mime_header(header_value: str) -> str:
    if not header_value:
        return ""
    try:
        decoded_parts = decode_header(header_value)
        header_text = ""
        for part, encoding in decoded_parts:
            if isinstance(part, bytes):
                header_text += part.decode(encoding or "utf-8", errors="ignore")
            else:
                header_text += part
        return header_text
    except Exception:
        return str(header_value)

def generate_xoauth2_raw(username: str, access_token: str) -> bytes:
    return f"user={username}\x01auth=Bearer {access_token}\x01\x01".encode("utf-8")

def generate_xoauth2_string(username: str, access_token: str) -> bytes:
    return base64.b64encode(generate_xoauth2_raw(username, access_token))

def _quote_folder(folder: str) -> str:
    if folder.startswith('"') and folder.endswith('"'):
        return folder
    return f'"{folder}"'

class EmailClient:
    @staticmethod
    def get_imap_connection(config, password: str = None, access_token: str = None):
        if config.imap_ssl:
            client = imaplib.IMAP4_SSL(
                config.imap_server, config.imap_port, timeout=DEFAULT_SOCKET_TIMEOUT
            )
        else:
            client = imaplib.IMAP4(
                config.imap_server, config.imap_port, timeout=DEFAULT_SOCKET_TIMEOUT
            )
        
        if access_token:
            raw_xauth = generate_xoauth2_raw(config.imap_user, access_token)
            # imaplib.IMAP4.authenticate automatically base64-encodes the callback return value
            client.authenticate('XOAUTH2', lambda x: raw_xauth)
        else:
            client.login(config.imap_user, password)
        return client

    @staticmethod
    def get_smtp_connection(config, password: str = None, access_token: str = None):
        if config.smtp_ssl:
            server = smtplib.SMTP_SSL(
                config.smtp_server, config.smtp_port, timeout=DEFAULT_SOCKET_TIMEOUT
            )
        else:
            server = smtplib.SMTP(
                config.smtp_server, config.smtp_port, timeout=DEFAULT_SOCKET_TIMEOUT
            )
            server.starttls()
        
        if access_token:
            server.ehlo()
            b64_xauth = generate_xoauth2_string(config.smtp_user, access_token).decode('utf-8')
            code, resp = server.docmd('AUTH', f'XOAUTH2 {b64_xauth}')
            if code != 235:
                raise RuntimeError(f"SMTP XOAUTH2 authentication failed ({code}): {resp}")
        else:
            server.login(config.smtp_user, password)
        return server

    @classmethod
    def fetch_folders(cls, config, password: str = None, access_token: str = None) -> List[str]:
        client = cls.get_imap_connection(config, password, access_token)
        try:
            status, folders = client.list()
            result = []
            if status == 'OK':
                for f in folders:
                    parts = f.decode('utf-8').split(' "/" ')
                    if len(parts) > 1:
                        name = parts[1].strip('"')
                        result.append(name)
                    else:
                        # Fallback for other folder delimiters
                        parts = f.decode('utf-8').split(' ')
                        if len(parts) > 0:
                            result.append(parts[-1].strip('"'))
            return result
        finally:
            client.logout()

    @classmethod
    def fetch_messages(
        cls,
        config,
        password: str = None,
        folder: str = "INBOX",
        limit: int = 20,
        offset: int = 0,
        access_token: str = None,
        unread_only: bool = False,
        search_query: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        client = cls.get_imap_connection(config, password, access_token)
        try:
            client.select(_quote_folder(folder), readonly=True)

            base_flag = 'UNSEEN' if unread_only else 'ALL'
            needs_local_filter = False
            clean_q = (
                search_query.replace('"', '').replace('\r', ' ').replace('\n', ' ').strip()
                if search_query
                else ""
            )

            if clean_q:
                quoted_q = f'"{clean_q}"'
                criteria = (
                    f'UNSEEN OR SUBJECT {quoted_q} FROM {quoted_q}'
                    if unread_only
                    else f'OR SUBJECT {quoted_q} FROM {quoted_q}'
                )
                status = None
                messages = [b""]
                try:
                    if clean_q.isascii():
                        status, messages = client.uid('search', None, criteria)
                    else:
                        status, messages = client.uid('search', 'UTF-8', criteria.encode('utf-8'))
                except Exception:
                    status = None

                if status != 'OK':
                    status, messages = client.uid('search', None, base_flag)
                    needs_local_filter = True
            else:
                status, messages = client.uid('search', None, base_flag)

            if status != 'OK' or not messages or not messages[0]:
                return []

            uids = list(reversed(messages[0].split()))  # Newest first
            if needs_local_filter:
                candidate_uids = uids[offset : offset + max(limit * 4, 60)]
            else:
                candidate_uids = uids[offset : offset + limit]

            if not candidate_uids:
                return []

            uid_set = b",".join(candidate_uids)
            status, data = client.uid(
                'fetch',
                uid_set,
                '(UID BODY.PEEK[HEADER.FIELDS (SUBJECT FROM TO DATE)])',
            )
            if status != 'OK' or not data:
                return []

            parsed_by_uid: Dict[str, Dict[str, Any]] = {}
            fallback_items: List[Dict[str, Any]] = []
            for entry in data:
                if not isinstance(entry, tuple) or len(entry) < 2:
                    continue
                meta_bytes, header_bytes = entry[0], entry[1]
                if not isinstance(header_bytes, (bytes, bytearray)):
                    continue

                msg = email.message_from_bytes(header_bytes)
                subject = decode_mime_header(msg.get("Subject", "Sin Asunto"))
                sender = decode_mime_header(msg.get("From", ""))
                to = decode_mime_header(msg.get("To", ""))
                date = decode_mime_header(msg.get("Date", ""))

                uid_match = (
                    re.search(rb'UID\s+(\d+)', meta_bytes)
                    if isinstance(meta_bytes, (bytes, bytearray))
                    else None
                )
                uid_str = uid_match.group(1).decode('utf-8') if uid_match else None
                item = {
                    "uid": uid_str or "",
                    "subject": subject,
                    "from": sender,
                    "to": to,
                    "date": date,
                }
                if uid_str:
                    parsed_by_uid[uid_str] = item
                else:
                    fallback_items.append(item)

            result = []
            q_lower = clean_q.lower()
            fallback_idx = 0
            for uid_bytes in candidate_uids:
                uid_str = uid_bytes.decode('utf-8')
                item = parsed_by_uid.get(uid_str)
                if item is None and fallback_idx < len(fallback_items):
                    item = {**fallback_items[fallback_idx], "uid": uid_str}
                    fallback_idx += 1
                if item is None:
                    continue
                if needs_local_filter and q_lower not in f"{item['subject']} {item['from']}".lower():
                    continue
                result.append(item)
                if len(result) >= limit:
                    break
            return result
        finally:
            client.logout()

    @classmethod
    def fetch_message_detail(cls, config, password: str = None, folder: str = "INBOX", uid: str = None, access_token: str = None) -> Dict[str, Any]:
        client = cls.get_imap_connection(config, password, access_token)
        try:
            client.select(_quote_folder(folder), readonly=True)
            status, data = client.uid('fetch', uid.encode('utf-8'), '(RFC822)')
            if status != 'OK' or not data[0]:
                raise ValueError("Email not found")
            
            raw_email = data[0][1]
            msg = email.message_from_bytes(raw_email)
            
            subject = decode_mime_header(msg.get("Subject", "Sin Asunto"))
            sender = decode_mime_header(msg.get("From", ""))
            to = decode_mime_header(msg.get("To", ""))
            date = decode_mime_header(msg.get("Date", ""))
            
            text_body = ""
            html_body = ""
            attachments = []
            
            if msg.is_multipart():
                for part in msg.walk():
                    content_type = part.get_content_type()
                    content_disposition = str(part.get("Content-Disposition"))
                    
                    # Detect attachment
                    if "attachment" in content_disposition:
                        filename = part.get_filename()
                        if filename:
                            decoded_filename = decode_mime_header(filename)
                            attachments.append({
                                "filename": decoded_filename,
                                "content_type": content_type,
                                "size": len(part.get_payload(decode=True) or b'')
                            })
                    else:
                        if content_type == "text/plain":
                            payload = part.get_payload(decode=True) or b""
                            text_body += payload.decode(part.get_content_charset() or 'utf-8', errors='ignore')
                        elif content_type == "text/html":
                            payload = part.get_payload(decode=True) or b""
                            html_body += payload.decode(part.get_content_charset() or 'utf-8', errors='ignore')
            else:
                payload = msg.get_payload(decode=True) or b""
                text_body = payload.decode(msg.get_content_charset() or 'utf-8', errors='ignore')
                if msg.get_content_type() == "text/html":
                    html_body = text_body

            return {
                "uid": uid,
                "subject": subject,
                "from": sender,
                "to": to,
                "date": date,
                "text": text_body,
                "html": html_body or f"<pre style='font-family: sans-serif; white-space: pre-wrap;'>{html.escape(text_body)}</pre>",
                "attachments": attachments
            }
        finally:
            client.logout()

    @classmethod
    def send_email(cls, config, password: str = None, to: str = "", cc: list = None, subject: str = "", body: str = "", access_token: str = None):
        server = cls.get_smtp_connection(config, password, access_token)
        try:
            msg = MIMEMultipart('alternative')
            msg['Subject'] = subject
            msg['From'] = config.smtp_user
            msg['To'] = to
            if cc:
                msg['Cc'] = ", ".join(cc)
            
            msg.attach(MIMEText(body, 'plain', 'utf-8'))
            html_part = html.escape(body).replace("\n", "<br>")
            msg.attach(MIMEText(html_part, 'html', 'utf-8'))
            
            recipients = [to] + (cc or [])
            server.sendmail(config.smtp_user, recipients, msg.as_string())
        finally:
            server.quit()
