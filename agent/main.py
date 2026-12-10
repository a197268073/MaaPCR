import sys
from pathlib import Path

# 打包附帶的免安裝 Python 不會自動把腳本所在資料夾加進搜尋路徑，手動加上
sys.path.insert(0, str(Path(__file__).resolve().parent))
# 輸出到 MFA 日誌時逐行送出，不要累積到程式結束才出現
sys.stdout.reconfigure(line_buffering=True)

from maa.agent.agent_server import AgentServer
from maa.toolkit import Toolkit

import my_action
import my_reco
import roster
import shards
import shard_need


def main():
    Toolkit.init_option("./")

    if len(sys.argv) < 2:
        print("Usage: python main.py <socket_id>")
        print("socket_id is provided by AgentIdentifier.")
        sys.exit(1)

    socket_id = sys.argv[-1]

    AgentServer.start_up(socket_id)
    AgentServer.join()
    AgentServer.shut_down()


if __name__ == "__main__":
    main()
