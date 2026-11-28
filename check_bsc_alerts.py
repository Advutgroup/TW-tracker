import json
import os
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import requests

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]
WATCH_ADDRESS = os.environ.get("WATCH_ADDRESS", "0xB52E298f6341D70C19C35a44B6578186560CF8d1").lower()
BSC_RPC_URL = os.environ.get("BSC_RPC_URL", "https://bsc-dataseed.bnbchain.org")
LOCAL_TZ = ZoneInfo("Asia/Dhaka")
STATE_FILE = "last_seen_tx.json"

TRANSFER_TOPIC0 = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
BSC_TOKENS = {
    "0x55d398326f99059ff775485246999027b3197955": {"symbol": "USDT", "decimals": 18},
    "0x8ac76a51cc950d9822d68b83fe1ad97b32cd580d": {"symbol": "USDC", "decimals": 18},
    "0xe9e7cea3dedca5984780bafc599bd69add087d56": {"symbol": "BUSD", "decimals": 18},
}


def rpc_call(method: str, params: list):
    payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    res = requests.post(BSC_RPC_URL, json=payload, timeout=20).json()
    return res.get("result")


def pad_topic_address(address: str) -> str:
    return "0x" + address.lower().replace("0x", "").zfill(64)


def load_last_tx() -> str | None:
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f).get("last_tx")
    return None


def save_last_tx(tx_hash: str):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump({"last_tx": tx_hash}, f)


def get_token_balance_raw(address: str, contract: str) -> int | None:
    data = "0x70a08231" + address.lower().replace("0x", "").zfill(64)
    res = rpc_call("eth_call", [{"to": contract, "data": data}, "latest"])
    if isinstance(res, str) and res.startswith("0x"):
        return int(res, 16)
    return None


def send_telegram(text: str):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    requests.post(
        url,
        json={
            "chat_id": CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        timeout=20,
    ).raise_for_status()


def main():
    latest_hex = rpc_call("eth_blockNumber", [])
    if not isinstance(latest_hex, str) or not latest_hex.startswith("0x"):
        return
    latest_block = int(latest_hex, 16)
    from_block = hex(max(0, latest_block - 2500))
    to_block = hex(latest_block)
    padded_addr = pad_topic_address(WATCH_ADDRESS)

    logs = []
    for topics in (
        [TRANSFER_TOPIC0, None, padded_addr],
        [TRANSFER_TOPIC0, padded_addr, None],
    ):
        part = rpc_call(
            "eth_getLogs",
            [{"fromBlock": from_block, "toBlock": to_block, "topics": topics}],
        )
        if isinstance(part, list):
            logs.extend(part)

    if not logs:
        return

    logs.sort(key=lambda x: (int(x["blockNumber"], 16), int(x["logIndex"], 16)))
    top = logs[-1]
    tx_hash = top["transactionHash"]
    prev_tx = load_last_tx()

    if tx_hash == prev_tx:
        return

    save_last_tx(tx_hash)
    if prev_tx is None:
        return

    contract = top["address"].lower()
    meta = BSC_TOKENS.get(contract, {"symbol": contract[:6] + ".." + contract[-4:], "decimals": 18})
    decimals = meta["decimals"]
    symbol = meta["symbol"]
    raw_val = int(top["data"], 16)
    amount = raw_val / (10 ** decimals)

    sender = "0x" + top["topics"][1][-40:].lower()
    receiver = "0x" + top["topics"][2][-40:].lower()
    is_incoming = receiver == WATCH_ADDRESS
    badge = "🟢 INCOMING" if is_incoming else "🔴 OUTGOING"

    block_num = int(top["blockNumber"], 16)
    confs = max(1, latest_block - block_num + 1)

    block_info = rpc_call("eth_getBlockByNumber", [top["blockNumber"], False])
    ts = (
        int(block_info["timestamp"], 16)
        if isinstance(block_info, dict) and "timestamp" in block_info
        else int(datetime.now(timezone.utc).timestamp())
    )
    dt_str = datetime.fromtimestamp(ts, tz=LOCAL_TZ).strftime("%Y-%m-%d %H:%M:%S %Z")

    after_raw = get_token_balance_raw(WATCH_ADDRESS, contract)
    if after_raw is not None:
        before_raw = max(0, after_raw - raw_val) if is_incoming else after_raw + raw_val
        bal_lines = (
            f"<b>7. Previous Balance:</b> {before_raw / (10 ** decimals):,.4f} <b>{symbol}</b>\n"
            f"<b>8. New Balance:</b> {after_raw / (10 ** decimals):,.4f} <b>{symbol}</b>\n"
        )
    else:
        bal_lines = (
            "<b>7. Previous Balance:</b> Unavailable\n"
            "<b>8. New Balance:</b> Unavailable\n"
        )

    msg = (
        f"<b>{badge} — BNB Smart Chain</b>\n\n"
        f"<b>1. Date &amp; Time:</b> {dt_str}\n"
        f"<b>2. Amount:</b> {amount:,.4f} <b>{symbol}</b> (BNB Smart Chain)\n"
        f"<b>3. TXID:</b> <code>{tx_hash}</code>\n"
        f"<b>4. Block &amp; Confirmations:</b> {block_num:,} ({confs:,} confirmations)\n"
        f"<b>5. Sender Wallet:</b> <code>{sender}</code>\n"
        f"{bal_lines}"
        f"<b>6. Explorer:</b> <a href='https://bscscan.com/tx/{tx_hash}'>View on BNB Smart Chain Explorer</a>"
    )
    send_telegram(msg)


if __name__ == "__main__":
    main()