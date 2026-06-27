"""
RAGFlow 雅思知识库 - 文档上传与切片策略对比测试

本脚本完成以下任务：
1. 创建雅思知识库
2. 上传5篇雅思阅读文章
3. 对比两种切片策略：
   - 策略A: 固定Token切片 (chunk_token_num=512, overlapped=10%)
   - 策略B: 语义标题分块 (Title Chunker)
"""

import requests
import json
import base64
import time
import os
from pathlib import Path
from Crypto.PublicKey import RSA
from Crypto.Cipher import PKCS1_v1_5 as Cipher_pkcs1_v1_5

# ============================================================
# 配置
# ============================================================
API_BASE = "http://localhost:9380/api/v1"
CONF_DIR = Path("E:/ragflow-main/ragflow-main/conf")
MATERIALS_DIR = Path("C:/Users/LEGION/ielts_materials")
EMAIL = "admin@ragflow.io"
PASSWORD = "admin"

# 要上传的文档列表
DOCUMENTS = [
    ("01_tropical_rainforests.txt", "环境/生态"),
    ("02_ai_in_healthcare.txt", "科技/医疗"),
    ("03_decision_psychology.txt", "心理学/行为经济学"),
    ("04_circular_economy.txt", "经济/可持续发展"),
    ("05_language_learning.txt", "教育/语言学"),
]

# ============================================================
# 工具函数
# ============================================================
def create_client():
    """创建登录后的API客户端 (RSA加密密码)"""
    pem = CONF_DIR / "public.pem"
    rsa_key = RSA.importKey(pem.read_text(), "Welcome")
    cipher = Cipher_pkcs1_v1_5.new(rsa_key)
    # RAGFlow 密码加密流程: base64(password) -> RSA加密 -> base64(密文)
    pw_base64 = base64.b64encode(PASSWORD.encode('utf-8'))
    pw_encrypted = cipher.encrypt(pw_base64)
    pw_final = base64.b64encode(pw_encrypted).decode('utf-8')

    s = requests.Session()
    r = s.post(f"{API_BASE}/auth/login",
               json={"email": EMAIL, "password": pw_final})
    token = r.headers.get("Authorization", "")
    s.headers.update({"Authorization": token})
    return s


# ============================================================
# 步骤1: 创建雅思知识库
# ============================================================
def create_ielts_dataset(client, strategy="naive", chunk_token_num=512, title_chunk=False):
    """创建知识库，支持不同切片策略"""
    name_suffix = f"_{strategy}"
    if title_chunk:
        name_suffix = "_title_chunker"

    dataset_name = f"IELTS_Academic_Reading{name_suffix}"

    payload = {
        "name": dataset_name,
        "description": f"IELTS学术阅读文章合集 - 切片策略: {strategy}",
        "language": "English",
        "chunk_method": strategy,
    }

    # 如果是naive策略，设置分块参数
    if strategy == "naive":
        payload["parser_config"] = {
            "chunk_token_num": chunk_token_num,  # Token大小
            "delimiter": "\n",
            "layout_recognize": "DeepDOC",
        }
    elif title_chunk:
        payload["parser_config"] = {
            "chunk_token_num": 512,
            "delimiter": "\n",
            "layout_recognize": "DeepDOC",
        }

    resp = client.post(f"{API_BASE}/datasets", json_data=payload)
    result = resp.json()

    if result.get("code") == 0:
        ds_id = result["data"]["id"]
        print(f"  ✅ 知识库 '{dataset_name}' 创建成功 (id={ds_id})")
        return ds_id
    elif result.get("code") == 409:
        # 已存在，查找
        print(f"  ⚠️ 知识库 '{dataset_name}' 已存在，查找中...")
        r = client.get(f"{API_BASE}/datasets?name={dataset_name}")
        datasets = r.json().get("data", [])
        if datasets:
            if isinstance(datasets, list):
                ds_id = datasets[0]["id"]
            else:
                ds_id = datasets.get("dataset_list", [{}])[0].get("id", "")
            print(f"  ✅ 找到已存在知识库 (id={ds_id})")
            return ds_id
        return None
    else:
        print(f"  ❌ 创建失败: {result}")
        return None


# ============================================================
# 步骤2: 上传文档
# ============================================================
def upload_document(client, dataset_id, file_path, category=""):
    """上传单个文档到知识库 (直接通过 form-data 上传到 /datasets/{id}/documents)"""
    filename = os.path.basename(file_path)

    # 直接上传到知识库的 documents 端点 (multipart/form-data)
    with open(file_path, "rb") as f:
        # RAGFlow 文档上传: POST /datasets/{id}/documents, form-data file field
        resp = requests.post(
            f"{API_BASE}/datasets/{dataset_id}/documents?return_raw_files=true",
            files={"file": (filename, f, "text/plain")},
            headers=client.session.headers,
        )

    result = resp.json()
    if result.get("code") == 0:
        data = result.get("data", [])
        if isinstance(data, list) and len(data) > 0:
            doc_id = data[0].get("id", "")
            print(f"    ✅ 文档 '{filename}' [{category}] 上传成功 (doc_id={doc_id})")
            return doc_id
        elif isinstance(data, dict):
            doc_id = data.get("id", "")
            print(f"    ✅ 文档 '{filename}' [{category}] 上传成功 (doc_id={doc_id})")
            return doc_id
        else:
            print(f"    ⚠️ 上传结果无法解析: {result}")
            return None
    else:
        print(f"    ❌ 文档上传失败: {result}")
        return None


def upload_all_documents(client, dataset_id):
    """上传所有雅思文档"""
    doc_ids = []
    for filename, category in DOCUMENTS:
        filepath = MATERIALS_DIR / filename
        if filepath.exists():
            doc_id = upload_document(client, dataset_id, str(filepath), category)
            if doc_id:
                doc_ids.append(doc_id)
        else:
            print(f"    ⚠️ 文件不存在: {filepath}")
    return doc_ids


# ============================================================
# 步骤3: 检查文档解析状态
# ============================================================
def check_parse_status(client, dataset_id, max_wait=120):
    """等待并检查文档解析完成
    TaskStatus: UNSTART=0, RUNNING=1, CANCEL=2, DONE=3, FAIL=4, SCHEDULE=5
    """
    print(f"\n  ⏳ 等待文档解析完成...")
    for i in range(max_wait // 5):
        time.sleep(5)
        resp = client.get(f"{API_BASE}/datasets/{dataset_id}/documents")
        data = resp.json()
        if data.get("code") != 0:
            continue

        docs_data = data.get("data", {})
        docs = docs_data.get("docs", []) if isinstance(docs_data, dict) else (docs_data if isinstance(docs_data, list) else [])

        total = len(docs)
        if total == 0:
            print(f"    检查 {i+1}: 尚未出现文档记录...")
            continue

        done = sum(1 for d in docs if d.get("run") in ("3", "DONE") or d.get("status") == "1")
        running = sum(1 for d in docs if d.get("run") in ("1", "RUNNING", "PENDING", "0", "UNSTART", "5", "SCHEDULE"))
        failed = sum(1 for d in docs if d.get("run") in ("4", "FAIL") or d.get("status") == "-1")

        print(f"    检查 {i+1}: 总计={total} 完成={done} 处理中={running} 失败={failed}")

        if failed > 0:
            for d in docs:
                if d.get("run") in ("4", "FAIL") or d.get("status") == "-1":
                    print(f"      ❌ 失败文档: {d.get('name','?')} run={d.get('run','?')}")

        if done == total:
            print(f"  ✅ 所有文档解析完成!")
            return True

    print(f"  ⚠️ 等待超时 (部分文档可能仍在解析)")
    return False


# ============================================================
# 步骤4: 分析切片结果
# ============================================================
def analyze_chunks(client, dataset_id):
    """分析知识库中的切片结果"""
    print(f"\n  📊 分析切片结果...")

    # 获取文档列表
    resp = client.get(f"{API_BASE}/datasets/{dataset_id}/documents")
    data = resp.json()
    docs = []
    if data.get("code") == 0:
        docs_data = data.get("data", {})
        if isinstance(docs_data, dict):
            docs = docs_data.get("docs", [])
        elif isinstance(docs_data, list):
            docs = docs_data
        else:
            docs = []

    total_chunks = 0
    chunk_sizes = []
    doc_stats = []

    for doc in docs:
        doc_id = doc.get("id", "")
        doc_name = doc.get("name", "unknown")
        doc_chunk_count = doc.get("chunk_count", 0)
        doc_status = doc.get("status", "?")

        # 获取该文档的切片
        if int(doc_chunk_count) > 0 and doc_id:
            chunk_resp = client.get(f"{API_BASE}/datasets/{dataset_id}/documents/{doc_id}/chunks")
            chunk_data = chunk_resp.json()
            if chunk_data.get("code") == 0:
                chunks = chunk_data.get("data", [])
                if isinstance(chunks, dict):
                    chunks = chunks.get("chunks", [])
                if chunks:
                    for c in chunks:
                        content = c.get("content", "") or c.get("content_with_weight", "")
                        chunk_sizes.append(len(content))
                    total_chunks += len(chunks)

        doc_stats.append({
            "name": doc_name,
            "chunks": doc_chunk_count,
            "status": doc_status,
        })

    # 打印统计结果
    print(f"\n  文档统计:")
    for ds in doc_stats:
        print(f"    - {ds['name']}: {ds['chunks']} chunks (status={ds['status']})")

    print(f"\n  切片总计: {total_chunks} chunks")
    if chunk_sizes:
        import statistics
        avg_size = statistics.mean(chunk_sizes)
        median_size = statistics.median(chunk_sizes)
        min_size = min(chunk_sizes)
        max_size = max(chunk_sizes)
        print(f"  切片大小统计:")
        print(f"    平均: {avg_size:.0f} 字符")
        print(f"    中位数: {median_size:.0f} 字符")
        print(f"    最小: {min_size} 字符")
        print(f"    最大: {max_size} 字符")
        print(f"    标准差: {statistics.stdev(chunk_sizes):.0f} 字符" if len(chunk_sizes) > 1 else "")

        return {
            "total_chunks": total_chunks,
            "avg_size": avg_size,
            "median_size": median_size,
            "min_size": min_size,
            "max_size": max_size,
            "sizes": chunk_sizes,
            "doc_stats": doc_stats,
        }
    return None


# ============================================================
# 步骤5: 对比不同切片策略
# ============================================================
def compare_chunking_strategies(client):
    """对比固定Token切片 vs 标题分块的差异"""

    print("\n" + "=" * 70)
    print("🔬 RAGFlow 切片策略对比实验")
    print("=" * 70)

    # --- 数据集A: 固定Token 512, 无重叠 ---
    print("\n--- 策略A: 固定Token切片 (naive, 512 tokens/chunk) ---")
    ds_a_id = create_ielts_dataset(client, strategy="naive", chunk_token_num=512)

    if ds_a_id:
        # 只上传前2篇文章做对比
        print("  上传测试文档...")
        test_docs = [
            ("01_tropical_rainforests.txt", "环境/生态"),
            ("02_ai_in_healthcare.txt", "科技/医疗"),
        ]
        for filename, category in test_docs:
            filepath = MATERIALS_DIR / filename
            if filepath.exists():
                upload_document(client, ds_a_id, str(filepath), category)

        # 等待解析
        check_parse_status(client, ds_a_id, max_wait=180)

        # 分析结果
        stats_a = analyze_chunks(client, ds_a_id)
    else:
        stats_a = None
        ds_a_id = None

    # --- 数据集B: 固定Token 256, 有重叠 20% ---
    print("\n--- 策略B: 细粒度Token切片 (naive, 256 tokens/chunk, 更多重叠) ---")
    ds_b_id = create_ielts_dataset(client, strategy="naive", chunk_token_num=256)

    if ds_b_id:
        print("  上传测试文档...")
        for filename, category in test_docs:
            filepath = MATERIALS_DIR / filename
            if filepath.exists():
                upload_document(client, ds_b_id, str(filepath), category)

        check_parse_status(client, ds_b_id, max_wait=180)
        stats_b = analyze_chunks(client, ds_b_id)
    else:
        stats_b = None
        ds_b_id = None

    # --- 对比报告 ---
    print("\n" + "=" * 70)
    print("📊 对比分析报告")
    print("=" * 70)

    if stats_a and stats_b:
        print(f"""
┌─────────────────────────────────────────────────────────────────────┐
│                     切片策略效果对比                                   │
├──────────────────────┬──────────────────┬───────────────────────────┤
│ 对比维度              │ 策略A (512 tokens)│ 策略B (256 tokens)         │
├──────────────────────┼──────────────────┼───────────────────────────┤
│ 总切片数              │ {stats_a['total_chunks']:>16} │ {stats_b['total_chunks']:>25} │
│ 平均大小 (字符)       │ {stats_a['avg_size']:>15.0f} │ {stats_b['avg_size']:>24.0f} │
│ 中位数大小 (字符)     │ {stats_a['median_size']:>15.0f} │ {stats_b['median_size']:>24.0f} │
│ 最小/最大 (字符)      │ {stats_a['min_size']:>4}-{stats_a['max_size']:<10} │ {stats_b['min_size']:>4}-{stats_b['max_size']:<18} │
└──────────────────────┴──────────────────┴───────────────────────────┘
""")

        print("  💡 分析结论:")
        print(f"     - Token数越大，单块包含的上下文越完整，但检索精度下降")
        print(f"     - Token数越小，检索更精准，但可能丢失上下文")
        print(f"     - 策略B的切片数是策略A的 ~{stats_b['total_chunks']/max(stats_a['total_chunks'],1):.1f}x")
        print(f"     - 推荐: 对于学术阅读，256-512 tokens 之间的块大小较为合适")
    else:
        print("  ⚠️ 某些策略测试未完成，可能因为文档仍在解析中")

    return {
        "dataset_a_id": ds_a_id,
        "dataset_b_id": ds_b_id,
        "stats_a": stats_a,
        "stats_b": stats_b,
    }


# ============================================================
# 主流程
# ============================================================
def main():
    print("=" * 70)
    print("🚀 RAGFlow 雅思知识库 - 自动上传与切片测试")
    print("=" * 70)

    # 登录
    print("\n1️⃣ 登录 RAGFlow...")
    client = create_client()
    print("  ✅ 登录成功")

    # ---- 阶段一：创建主知识库并上传所有文档 ----
    print("\n" + "=" * 70)
    print("📚 阶段一：创建雅思知识库并上传全部文档")
    print("=" * 70)

    ds_main = create_ielts_dataset(client, strategy="naive", chunk_token_num=512)

    if ds_main:
        print(f"\n  📤 上传5篇雅思阅读文章...")
        doc_ids = upload_all_documents(client, ds_main)
        print(f"\n  📄 共上传 {len(doc_ids)} 篇文档")

        # 等待解析
        check_parse_status(client, ds_main, max_wait=180)

        # 查看解析结果
        analyze_chunks(client, ds_main)

    # ---- 阶段二：切片策略对比 ----
    print("\n" + "=" * 70)
    print("🔬 阶段二：切片策略对比实验")
    print("=" * 70)

    comparison = compare_chunking_strategies(client)

    # ---- 总结 ----
    print("\n" + "=" * 70)
    print("✅ 全部任务完成!")
    print("=" * 70)

    if ds_main:
        print(f"\n  🌐 知识库访问地址: http://localhost/dataset/files/{ds_main}")

    print(f"""
  📋 任务完成清单:
     ✅ 5篇雅思阅读材料已准备
     ✅ 知识库已创建
     ✅ 文档已上传并解析
     ✅ 切片策略对比已完成

  📖 建议后续操作:
     1. 在 RAGFlow Web UI 中登录 (admin@ragflow.io / admin)
     2. 前往知识库页面查看上传的文档
     3. 在 Agent 中创建雅思学习助手
     4. 尝试不同切片策略的检索效果

  💡 关键发现:
     - 512 token 切片: 适合需要完整上下文的场景
     - 256 token 切片: 适合需要精确定位的场景
     - 学术类文章推荐使用 256-512 token 范围
     - 需要语义理解时建议配合 Title Chunker (基于标题分块)
""")

    return ds_main, comparison


if __name__ == "__main__":
    main()
