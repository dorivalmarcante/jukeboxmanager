import os
from dotenv import load_dotenv
from flask import Flask, render_template, request, redirect, url_for, flash, Response
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import or_, func
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from flask_bcrypt import Bcrypt
from flask_mail import Mail, Message
from itsdangerous import URLSafeTimedSerializer, SignatureExpired
import csv
import io
from werkzeug.utils import secure_filename

# Carrega as variáveis de ambiente do arquivo .env
load_dotenv()

app = Flask(__name__)

# --- Configurações da Aplicação ---
app.config['SECRET_KEY'] = os.getenv('SECRET_KEY', 'default-fallback-secret-key-for-development')

# Configuração do banco - SQLite local ou PostgreSQL para produção
DATABASE_URL = os.getenv('DATABASE_URL')
if DATABASE_URL:
    # Para produção (Vercel + PostgreSQL)
    if DATABASE_URL.startswith('postgres://'):
        DATABASE_URL = DATABASE_URL.replace('postgres://', 'postgresql://')
    app.config['SQLALCHEMY_DATABASE_URI'] = DATABASE_URL
else:
    # Para desenvolvimento local (SQLite)
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + os.path.join(os.path.abspath(os.path.dirname(__file__)), 'instance', 'jukebox.db')

app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024  # 16MB max file size

# Configuração de E-mail
app.config['MAIL_SERVER'] = os.getenv('MAIL_SERVER')
app.config['MAIL_PORT'] = int(os.getenv('MAIL_PORT', 587))
app.config['MAIL_USE_TLS'] = os.getenv('MAIL_USE_TLS', 'true').lower() in ['true', 'on', '1']
app.config['MAIL_USERNAME'] = os.getenv('MAIL_USERNAME')
app.config['MAIL_PASSWORD'] = os.getenv('MAIL_PASSWORD')
app.config['MAIL_DEFAULT_SENDER'] = ('Jukebox Manager', app.config['MAIL_USERNAME'])

# --- Inicialização das Extensões ---
db = SQLAlchemy(app)
bcrypt = Bcrypt(app)
mail = Mail(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'
login_manager.login_message = 'Por favor, faça o login para acessar esta página.'
login_manager.login_message_category = 'info'
s = URLSafeTimedSerializer(app.config['SECRET_KEY'])

# --- Modelos do Banco de Dados ---
class Admin(db.Model, UserMixin):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password = db.Column(db.String(120), nullable=False)

@login_manager.user_loader
def load_user(user_id):
    return Admin.query.get(int(user_id))

class Genero(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(100), unique=True, nullable=False)
    cantores = db.relationship('Cantor', backref='genero', lazy=True)

class Cantor(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(150), unique=True, nullable=False)
    genero_id = db.Column(db.Integer, db.ForeignKey('genero.id'), nullable=False)
    musicas = db.relationship('Musica', backref='cantor', lazy=True)

class Musica(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(200), nullable=False)
    cantor_id = db.Column(db.Integer, db.ForeignKey('cantor.id'), nullable=False)

# --- Rotas Públicas ---
@app.route('/')
def index():
    return render_template('public/index.html')

@app.route('/search', methods=['POST'])
def search():
    termo_busca = request.form.get('q', '')
    resultados = []
    if termo_busca:
        termo_like = f"%{termo_busca}%"
        resultados = Musica.query.join(Cantor).filter(
            or_(Musica.nome.ilike(termo_like), Cantor.nome.ilike(termo_like))
        ).order_by(Cantor.nome, Musica.nome).all()
    return render_template('public/_search_results.html', resultados=resultados, termo_busca=termo_busca)

@app.route('/sugestao', methods=['POST'])
def sugestao():
    nome_musica = request.form.get('nome_musica_sugerida')
    if nome_musica:
        try:
            msg = Message(
                'Nova Sugestão de Música para a Jukebox',
                sender=('Jukebox Manager', os.getenv('ADMIN_EMAIL')),
                recipients=[os.getenv('ADMIN_EMAIL')]
            )
            msg.body = f'Uma nova sugestão de música foi enviada através do site: {nome_musica}'
            with app.app_context():
                mail.send(msg)
            flash('Obrigado! Sua sugestão foi enviada com sucesso.', 'success')
        except Exception as e:
            flash('Ocorreu um erro ao enviar sua sugestão. Por favor, tente novamente mais tarde.', 'danger')
            print(f"Erro ao enviar e-mail: {e}")
    else:
        flash('Por favor, preencha o nome da música.', 'warning')
    return redirect(url_for('index'))

# --- Rotas de Autenticação e Senha ---
@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('admin_generos'))
    if request.method == 'POST':
        user = Admin.query.filter_by(username=request.form.get('username')).first()
        if user and bcrypt.check_password_hash(user.password, request.form.get('password')):
            login_user(user)
            next_page = request.args.get('next')
            return redirect(next_page or url_for('admin_generos'))
        else:
            flash('Login falhou. Verifique o usuário e a senha.', 'danger')
    return render_template('login.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    flash('Você foi desconectado com sucesso.', 'success')
    return redirect(url_for('login'))

@app.route('/reset_password', methods=['GET', 'POST'])
def reset_password_request():
    if request.method == 'POST':
        user = Admin.query.filter_by(email=request.form['email']).first()
        if user:
            token = s.dumps(user.email, salt='password-reset-salt')
            msg = Message(
                'Redefinição de Senha',
                sender=('Jukebox Manager', os.getenv('ADMIN_EMAIL')),
                recipients=[user.email]
            )
            link = url_for('reset_with_token', token=token, _external=True)
            msg.body = f'Seu link para redefinir a senha é: {link}\n\nSe você não solicitou esta redefinição, ignore este e-mail.'
            with app.app_context():
                mail.send(msg)
            flash('Um e-mail foi enviado com as instruções para redefinir sua senha.', 'info')
            return redirect(url_for('login'))
        else:
            flash('O e-mail informado não foi encontrado no sistema.', 'warning')
    return render_template('reset_password_request.html')

@app.route('/reset_password/<token>', methods=['GET', 'POST'])
def reset_with_token(token):
    try:
        email = s.loads(token, salt='password-reset-salt', max_age=3600)
    except SignatureExpired:
        flash('O link de redefinição de senha expirou. Por favor, solicite um novo.', 'danger')
        return redirect(url_for('reset_password_request'))
    except:
        flash('O link de redefinição de senha é inválido.', 'danger')
        return redirect(url_for('reset_password_request'))

    if request.method == 'POST':
        password = request.form['password']
        confirm_password = request.form['confirm_password']
        if password != confirm_password:
            flash('As senhas não coincidem.', 'danger')
            return render_template('reset_token.html', token=token)

        user = Admin.query.filter_by(email=email).first_or_404()
        user.password = bcrypt.generate_password_hash(password).decode('utf-8')
        db.session.commit()
        flash('Sua senha foi atualizada com sucesso! Você já pode fazer o login.', 'success')
        return redirect(url_for('login'))

    return render_template('reset_token.html', token=token)

# --- Rotas de Importação de Dados ---
@app.route('/admin/importar', methods=['GET', 'POST'])
@login_required
def importar_dados():
    if request.method == 'POST':
        if 'arquivo' not in request.files:
            flash('Nenhum arquivo foi selecionado.', 'danger')
            return redirect(request.url)
        
        arquivo = request.files['arquivo']
        if arquivo.filename == '':
            flash('Nenhum arquivo foi selecionado.', 'danger')
            return redirect(request.url)
        
        if arquivo and arquivo.filename.lower().endswith('.csv'):
            try:
                # Tenta diferentes codificações
                content = None
                arquivo_bytes = arquivo.stream.read()
                
                # Lista de codificações para tentar
                codificacoes = ['utf-8', 'utf-8-sig', 'iso-8859-1', 'windows-1252', 'cp1252']
                
                for encoding in codificacoes:
                    try:
                        content = arquivo_bytes.decode(encoding)
                        print(f"Arquivo decodificado com sucesso usando: {encoding}")
                        break
                    except UnicodeDecodeError:
                        continue
                
                if not content:
                    flash('Não foi possível ler o arquivo. Verifique a codificação.', 'danger')
                    return redirect(request.url)
                
                # Processa o CSV
                stream = io.StringIO(content, newline=None)
                csv_input = csv.DictReader(stream)
                
                sucessos = 0
                erros = []
                
                for linha_num, linha in enumerate(csv_input, start=2):
                    try:
                        # Limpa os dados (remove espaços e caracteres especiais)
                        genero_nome = linha.get('genero', '').strip()
                        cantor_nome = linha.get('cantor', '').strip()
                        musica_nome = linha.get('musica', '').strip()
                        
                        # Remove possíveis BOM (Byte Order Mark)
                        if genero_nome.startswith('\ufeff'):
                            genero_nome = genero_nome[1:]
                        
                        if not all([genero_nome, cantor_nome, musica_nome]):
                            erros.append(f"Linha {linha_num}: Dados incompletos")
                            continue
                        
                        # Busca ou cria o gênero
                        genero = Genero.query.filter(Genero.nome.ilike(genero_nome)).first()
                        if not genero:
                            genero = Genero(nome=genero_nome)
                            db.session.add(genero)
                            db.session.flush()
                        
                        # Busca ou cria o cantor
                        cantor = Cantor.query.filter(Cantor.nome.ilike(cantor_nome)).first()
                        if not cantor:
                            cantor = Cantor(nome=cantor_nome, genero_id=genero.id)
                            db.session.add(cantor)
                            db.session.flush()
                        
                        # Verifica se a música já existe para este cantor
                        musica_existente = Musica.query.filter_by(nome=musica_nome, cantor_id=cantor.id).first()
                        if not musica_existente:
                            musica = Musica(nome=musica_nome, cantor_id=cantor.id)
                            db.session.add(musica)
                            sucessos += 1
                        else:
                            erros.append(f"Linha {linha_num}: Música '{musica_nome}' já existe para '{cantor_nome}'")
                    
                    except Exception as e:
                        erros.append(f"Linha {linha_num}: Erro - {str(e)}")
                
                db.session.commit()
                
                if sucessos > 0:
                    flash(f'{sucessos} música(s) importada(s) com sucesso!', 'success')
                if erros:
                    flash(f'{len(erros)} erro(s) encontrado(s).', 'warning')
                    # Mostra apenas os primeiros 5 erros para não poluir a tela
                    for erro in erros[:5]:
                        flash(erro, 'danger')
                    if len(erros) > 5:
                        flash(f'... e mais {len(erros) - 5} erro(s).', 'info')
                
            except Exception as e:
                db.session.rollback()
                flash(f'Erro ao processar arquivo: {str(e)}', 'danger')
                print(f"Erro detalhado: {e}")  # Para debug nos logs
        else:
            flash('Por favor, envie um arquivo CSV válido.', 'danger')
    
    return render_template('admin_importar.html')

@app.route('/admin/exportar')
@login_required
def exportar_dados():
    output = io.StringIO()
    writer = csv.writer(output)
    
    writer.writerow(['genero', 'cantor', 'musica'])
    
    musicas = Musica.query.join(Cantor).join(Genero).order_by(Genero.nome, Cantor.nome, Musica.nome).all()
    for musica in musicas:
        writer.writerow([musica.cantor.genero.nome, musica.cantor.nome, musica.nome])
    
    output.seek(0)
    
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-disposition": "attachment; filename=jukebox_dados.csv"}
    )

# --- Rotas de Administração: GÊNEROS ---
@app.route('/admin/generos', methods=['GET', 'POST'])
@login_required
def admin_generos():
    if request.method == 'POST':
        nome_genero = request.form['nome_genero']
        if nome_genero:
            existente = Genero.query.filter(Genero.nome.ilike(nome_genero)).first()
            if not existente:
                novo_genero = Genero(nome=nome_genero)
                db.session.add(novo_genero)
                db.session.commit()
                flash(f'Gênero "{nome_genero}" adicionado com sucesso!', 'success')
            else:
                flash(f'O gênero "{nome_genero}" já existe.', 'warning')
        return redirect(url_for('admin_generos'))
    todos_os_generos = Genero.query.order_by(Genero.nome).all()
    return render_template('admin_generos.html', generos=todos_os_generos)

@app.route('/admin/generos/editar/<int:id>', methods=['GET', 'POST'])
@login_required
def editar_genero(id):
    genero = Genero.query.get_or_404(id)
    if request.method == 'POST':
        novo_nome = request.form['nome_genero']
        existente = Genero.query.filter(Genero.nome.ilike(novo_nome), Genero.id != id).first()
        if existente:
            flash('Já existe um gênero com este nome.', 'danger')
        else:
            genero.nome = novo_nome
            db.session.commit()
            flash('Gênero atualizado com sucesso!', 'success')
            return redirect(url_for('admin_generos'))
    return render_template('editar_genero.html', genero=genero)

@app.route('/admin/generos/excluir/<int:id>', methods=['POST'])
@login_required
def excluir_genero(id):
    genero = Genero.query.get_or_404(id)
    if genero.cantores:
        flash('Não é possível excluir este gênero, pois existem cantores associados a ele.', 'danger')
    else:
        db.session.delete(genero)
        db.session.commit()
        flash('Gênero excluído com sucesso!', 'success')
    return redirect(url_for('admin_generos'))

# --- Rotas de Administração: CANTORES ---
@app.route('/admin/cantores', methods=['GET', 'POST'])
@login_required
def admin_cantores():
    if request.method == 'POST':
        nome_cantor = request.form.get('nome_cantor')
        genero_id = request.form.get('genero_id')
        if nome_cantor and genero_id:
            existente = Cantor.query.filter(Cantor.nome.ilike(nome_cantor)).first()
            if not existente:
                novo_cantor = Cantor(nome=nome_cantor, genero_id=genero_id)
                db.session.add(novo_cantor)
                db.session.commit()
                flash(f'Cantor "{nome_cantor}" adicionado com sucesso!', 'success')
            else:
                flash(f'O cantor "{nome_cantor}" já existe.', 'warning')
        else:
            flash('Todos os campos são obrigatórios.', 'danger')
        return redirect(url_for('admin_cantores'))
    todos_os_cantores = Cantor.query.order_by(Cantor.nome).all()
    todos_os_generos = Genero.query.order_by(Genero.nome).all()
    return render_template('admin_cantores.html', cantores=todos_os_cantores, generos=todos_os_generos)

@app.route('/admin/cantores/editar/<int:id>', methods=['GET', 'POST'])
@login_required
def editar_cantor(id):
    cantor = Cantor.query.get_or_404(id)
    if request.method == 'POST':
        novo_nome = request.form.get('nome_cantor')
        novo_genero_id = request.form.get('genero_id')
        existente = Cantor.query.filter(Cantor.nome.ilike(novo_nome), Cantor.id != id).first()
        if existente:
            flash('Já existe um cantor com este nome.', 'danger')
        else:
            cantor.nome = novo_nome
            cantor.genero_id = novo_genero_id
            db.session.commit()
            flash('Cantor atualizado com sucesso!', 'success')
            return redirect(url_for('admin_cantores'))
    todos_os_generos = Genero.query.order_by(Genero.nome).all()
    return render_template('editar_cantor.html', cantor=cantor, generos=todos_os_generos)

@app.route('/admin/cantores/excluir/<int:id>', methods=['POST'])
@login_required
def excluir_cantor(id):
    cantor = Cantor.query.get_or_404(id)
    if cantor.musicas:
        flash('Não é possível excluir este cantor, pois existem músicas associadas a ele.', 'danger')
    else:
        db.session.delete(cantor)
        db.session.commit()
        flash('Cantor excluído com sucesso!', 'success')
    return redirect(url_for('admin_cantores'))

# --- Rotas de Administração: MÚSICAS ---
@app.route('/admin/musicas', methods=['GET', 'POST'])
@login_required
def admin_musicas():
    if request.method == 'POST':
        nome_musica = request.form.get('nome_musica')
        cantor_id = request.form.get('cantor_id')
        if nome_musica and cantor_id:
            existente = Musica.query.filter_by(nome=nome_musica, cantor_id=cantor_id).first()
            if not existente:
                nova_musica = Musica(nome=nome_musica, cantor_id=cantor_id)
                db.session.add(nova_musica)
                db.session.commit()
                flash(f'Música "{nome_musica}" adicionada com sucesso!', 'success')
            else:
                flash(f'Essa música já está cadastrada para este cantor.', 'warning')
        else:
            flash('Todos os campos são obrigatórios.', 'danger')
        return redirect(url_for('admin_musicas'))
    todas_as_musicas = Musica.query.join(Cantor).order_by(func.lower(Musica.nome), func.lower(Cantor.nome)).all()
    todos_os_cantores = Cantor.query.order_by(Cantor.nome).all()
    return render_template('admin_musicas.html', musicas=todas_as_musicas, cantores=todos_os_cantores)

@app.route('/admin/musicas/editar/<int:id>', methods=['GET', 'POST'])
@login_required
def editar_musica(id):
    musica = Musica.query.get_or_404(id)
    if request.method == 'POST':
        musica.nome = request.form.get('nome_musica')
        musica.cantor_id = request.form.get('cantor_id')
        db.session.commit()
        flash('Música atualizada com sucesso!', 'success')
        return redirect(url_for('admin_musicas'))
    todos_os_cantores = Cantor.query.order_by(Cantor.nome).all()
    return render_template('editar_musica.html', musica=musica, cantores=todos_os_cantores)

@app.route('/admin/musicas/excluir/<int:id>', methods=['POST'])
@login_required
def excluir_musica(id):
    musica = Musica.query.get_or_404(id)
    db.session.delete(musica)
    db.session.commit()
    flash('Música excluída com sucesso!', 'success')
    return redirect(url_for('admin_musicas'))

# --- Comandos de CLI (Command Line Interface) ---
@app.cli.command("create-db")
def create_db():
    """Cria todas as tabelas do banco de dados."""
    db.create_all()
    print("Banco de dados criado com sucesso.")

@app.cli.command("create-admin")
def create_admin():
    """Cria o usuário administrador inicial."""
    if Admin.query.first():
        print("Um usuário admin já existe.")
        return
    
    username = "admin"
    email = os.getenv('ADMIN_EMAIL')
    if not email:
        print("ERRO: A variável de ambiente ADMIN_EMAIL não está definida.")
        print("Por favor, configure seu e-mail no arquivo .env antes de criar o admin.")
        return
        
    password = "admin"
    
    hashed_password = bcrypt.generate_password_hash(password).decode('utf-8')
    admin = Admin(username=username, email=email, password=hashed_password)
    db.session.add(admin)
    db.session.commit()
    print(f"Admin '{username}' com email '{email}' criado com sucesso.")
    print("ATENÇÃO: A senha inicial é 'admin'. É altamente recomendável alterá-la.")

# Função para inicializar o banco automaticamente (para Vercel)
def init_db():
    """Inicializa o banco de dados se necessário"""
    try:
        # Tenta criar as tabelas se não existirem
        db.create_all()
        
        # Verifica se existe um admin, se não, cria um
        if not Admin.query.first():
            admin_email = os.getenv('ADMIN_EMAIL')
            if admin_email:
                hashed_password = bcrypt.generate_password_hash('admin').decode('utf-8')
                admin = Admin(username='admin', email=admin_email, password=hashed_password)
                db.session.add(admin)
                db.session.commit()
                print(f"Admin criado automaticamente: admin / admin")
    except Exception as e:
        print(f"Erro ao inicializar banco: {e}")

# Inicializa o banco quando o app carrega (para Vercel)
with app.app_context():
    init_db()

if __name__ == '__main__':
    app.run(debug=True)