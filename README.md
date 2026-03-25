安装python 3.12.3
验证安装    cmd：python --version、pip --version

安装 PostgreSQL 18.3.1
记住端口、超级用户密码；
新建数据库iot_db    CREATE DATABASE iot_db

拷贝整个项目文件夹，进入项目目录，打开 cmd
创建虚拟环境    python -m venv .venv
激活虚拟环境    .\.venv\Scripts\activate
#安装依赖	pip install -r requirements.txt
离线安装依赖    pip install --no-index --find-links=pkgs -r requirements.txt

复制 .env.example → .env
@file .env  配置 WEB_SESSION_SECRET、DEVICE_BEARER_TOKEN
生成随机串用    python -c "import secrets; print(secrets.token_urlsafe(32))"

复制 static\config\box_config.example.json → box_config.json
按现场情况修改

psql命令行进入数据库    \c iot_db
设备列表添加设备    INSERT INTO module (id, name) VALUES (160, '中控盒');

仍在项目根、已激活 .venv
启动（测试）    uvicorn main:app --host 127.0.0.1 --port 58000
本机浏览器访问  http://127.0.0.1:58000/docs
确认无报错后 Ctrl+C 停掉

安装 Nginx for Windows
@file fastapi.conf   按实际情况更改内容  复制到 Nginx/conf/conf.d/
@file nginx.conf	include conf.d/*.conf;

防火墙设置放行端口

网页打开    https://内网或外网地址:5443/app/
正常打开后  开关所有控制模块

下载 NSSM   https://nssm.cc/download ，解压，用 win64 与系统位数一致
管理员打开 cmd，到 nssm.exe 所在目录
安装服务    nssm install DDD_GKZHXT
在 NSSM 窗口填写    Application Path：.venv\Scripts\python.exe
Startup directory   D:\fastapi
Arguments   -m uvicorn main:app --host 127.0.0.1 --port 58000
I/O 标签设置日志文件路径
安装完成后  nssm start DDD_GKZHXT，并在 services.msc 里把该服务设为自动

#pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
