<?php
/**
 * Plugin Name: AIオフィスの関所（公開ゲート）
 * Description: 管理画面にログインした人以外（AIの連携・REST API・WordPress.com連携・WP-CLI）からの記事公開を、作業票の許可証があるときだけ通します。管理画面からの手動公開は止めません。
 * Version: 1.3.0
 * Author: AI Office
 * License: GPL-2.0-or-later
 *
 * 入れ方は2つ。どちらでも同じように働く。
 *   1. 管理画面の「プラグイン → 新規プラグインを追加 → プラグインのアップロード」でZIPを入れて有効化する（サーバーの知識は不要）。
 *   2. wp-content/mu-plugins/ai-office-gate.php に置く（必須プラグイン。有効化の操作は不要）。
 *
 * 止めるもの：投稿（post）を、下書きなどから「公開」「予約」に変える操作のうち、
 *             管理画面にログインした人のブラウザ以外から来たもの。
 *             （WordPress.com・Jetpackの連携〔AIのMCP接続を含む〕、アプリケーションパスワードのREST API、XML-RPC、WP-CLI）
 * 止めないもの：管理画面にログインした人の操作、公開済みの記事の更新、予約した記事の自動公開、固定ページ。
 *
 * 許可証は、作業票（scripts/article_job.py permit）が検品に合格した記事にだけ出す1行（aio1. で始まる）。
 * 付け方：WP-CLI は「wp aio-gate permit <投稿ID> <許可証>」。REST API は「POST /wp-json/aio-gate/v1/permit」に post_id と token。
 *         公開の要求そのものに aio_permit として添えてもよい。
 *         どの接続でも使える付け方：本文の末尾に「<!-- aio-permit:許可証 -->」を入れて保存する（公開のときに関所が取り除く）。
 *         状態（動いているか・止めた件数）は「GET /wp-json/aio-gate/v1/status」で、だれでも読める。記録の中身は、認証した人だけが読める。
 * 許可証の合い印は、写し間違いや途中で切れたものを見分けるためのもので、暗号の鍵ではない。
 * この関所は「作業票を通さない公開」を止めるための仕組みで、サーバーに入れる相手の悪意までは防げない。
 */

if ( ! defined( 'ABSPATH' ) ) {
	exit;
}
if ( defined( 'AIO_GATE_VERSION' ) ) {
	return;
}
define( 'AIO_GATE_VERSION', '1.3.0' );
define( 'AIO_GATE_META', '_aio_permit' );
if ( ! defined( 'AIO_GATE_MAX_AGE' ) ) {
	define( 'AIO_GATE_MAX_AGE', 72 * HOUR_IN_SECONDS );
}

/** 作業票で合格が必要な工程（公開の前まで）。 */
function aio_gate_stages() {
	return array( 'research', 'write', 'finish', 'images', 'draft', 'inspect' );
}

/** 関所で確かめる投稿タイプ。 */
function aio_gate_types() {
	return (array) apply_filters( 'aio_gate_post_types', array( 'post' ) );
}

function aio_gate_enabled() {
	return '0' !== (string) get_option( 'aio_gate_enabled', '1' );
}

/** この操作が、確かめる経路から来たか。cli＝WP-CLI、app＝アプリケーションパスワード、xmlrpc＝XML-RPC、api＝そのほかの外部の連携（WordPress.com・Jetpack など）、空＝管理画面にログインした人のブラウザ・自動の予約公開など。 */
function aio_gate_route() {
	if ( defined( 'WP_CLI' ) && WP_CLI ) {
		return 'cli';
	}
	if ( function_exists( 'rest_get_authenticated_app_password' ) && rest_get_authenticated_app_password() ) {
		return 'app';
	}
	if ( defined( 'XMLRPC_REQUEST' ) && XMLRPC_REQUEST ) {
		return 'xmlrpc';
	}
	if ( ( function_exists( 'wp_doing_cron' ) && wp_doing_cron() ) || ! function_exists( 'get_current_user_id' ) ) {
		return '';
	}
	$user_id = get_current_user_id();
	if ( ! $user_id ) {
		return '';
	}
	// 管理画面にログインした人のブラウザは、ログインのクッキーを持っている。持っていない要求は、外部の連携（WordPress.com・Jetpack など）から来ている。
	foreach ( array( 'logged_in', '' ) as $scheme ) {
		if ( (int) wp_validate_auth_cookie( '', $scheme ) === $user_id ) {
			return '';
		}
	}
	return 'api';
}

function aio_gate_route_label( $route ) {
	$labels = array( 'cli' => 'WP-CLI', 'app' => 'アプリケーションパスワード', 'xmlrpc' => 'XML-RPC', 'api' => '外部の連携（WordPress.com・Jetpack など）', 'admin' => '管理画面' );
	return isset( $labels[ $route ] ) ? $labels[ $route ] : $route;
}

function aio_gate_host( $value ) {
	$value = strtolower( trim( (string) $value ) );
	if ( false !== strpos( $value, '://' ) ) {
		$value = (string) wp_parse_url( $value, PHP_URL_HOST );
	}
	$value = preg_replace( '/[\/?#].*$/', '', $value );
	$value = preg_replace( '/:\d+$/', '', $value );
	return preg_replace( '/^www\./', '', $value );
}

/** 許可証の合い印。article_job.py の permit と同じ並びで計算する。 */
function aio_gate_seal( $p ) {
	return hash( 'sha256', implode( "\n", array( 'ai-office-gate-v1', $p['job_id'], (string) $p['post_id'], $p['host'], $p['article_sha256'], $p['issued_at'], implode( ',', $p['passes'] ), $p['build'] ) ) );
}

/**
 * 許可証を確かめる。
 *
 * @return array ok（通してよいか）、reason（通せない理由）、permit（読めた中身）
 */
function aio_gate_verify( $token, $post_id ) {
	$fail = function ( $reason ) {
		return array( 'ok' => false, 'reason' => $reason, 'permit' => array() );
	};
	$token = trim( (string) $token );
	if ( '' === $token ) {
		return $fail( '作業票の許可証が付いていません' );
	}
	if ( 0 !== strpos( $token, 'aio1.' ) ) {
		return $fail( '許可証の形が違います（aio1. で始まる1行をそのまま渡してください）' );
	}
	$body = strtr( substr( $token, 5 ), '-_', '+/' );
	$json = base64_decode( $body . str_repeat( '=', ( 4 - strlen( $body ) % 4 ) % 4 ), true );
	$p    = false === $json ? null : json_decode( $json, true );
	if ( ! is_array( $p ) ) {
		return $fail( '許可証を読めません（途中で切れていないか確かめてください）' );
	}
	foreach ( array( 'job_id', 'host', 'article_sha256', 'issued_at', 'build', 'seal' ) as $key ) {
		if ( ! isset( $p[ $key ] ) || ! is_string( $p[ $key ] ) || '' === $p[ $key ] ) {
			return $fail( '許可証の中身が足りません（' . $key . '）' );
		}
	}
	if ( ! isset( $p['v'], $p['post_id'], $p['passes'] ) || 1 !== $p['v'] || ! is_int( $p['post_id'] ) || ! is_array( $p['passes'] )
		|| array_filter( $p['passes'], 'is_string' ) !== $p['passes'] ) {
		return $fail( '許可証の形が違います' );
	}
	if ( ! hash_equals( aio_gate_seal( $p ), $p['seal'] ) ) {
		return $fail( '許可証が書き換えられているか、途中で切れています' );
	}
	if ( (int) $post_id !== $p['post_id'] ) {
		return $fail( sprintf( 'この許可証は別の投稿（ID %d）のものです', $p['post_id'] ) );
	}
	if ( aio_gate_host( $p['host'] ) !== aio_gate_host( home_url() ) ) {
		return $fail( sprintf( 'この許可証は別のサイト（%s）のものです', aio_gate_host( $p['host'] ) ) );
	}
	$missing = array_diff( aio_gate_stages(), $p['passes'] );
	if ( $missing ) {
		return $fail( '作業票で合格していない工程があります（' . implode( '・', $missing ) . '）' );
	}
	$issued = strtotime( $p['issued_at'] );
	if ( ! $issued || $issued - time() > 10 * MINUTE_IN_SECONDS ) {
		return $fail( '許可証の日時が正しくありません' );
	}
	if ( time() - $issued > AIO_GATE_MAX_AGE ) {
		return $fail( sprintf( '許可証の期限（%d時間）が切れています。作業票で permit を実行し直してください', AIO_GATE_MAX_AGE / HOUR_IN_SECONDS ) );
	}
	return array( 'ok' => true, 'reason' => '', 'permit' => $p );
}

function aio_gate_log( $kind, $post_id, $title, $route, $detail ) {
	$log = get_option( 'aio_gate_log', array() );
	if ( ! is_array( $log ) ) {
		$log = array();
	}
	array_unshift(
		$log,
		array(
			'at'      => time(),
			'kind'    => $kind,
			'post_id' => (int) $post_id,
			'title'   => mb_substr( wp_strip_all_tags( (string) $title ), 0, 80 ),
			'route'   => $route,
			'detail'  => mb_substr( (string) $detail, 0, 200 ),
		)
	);
	update_option( 'aio_gate_log', array_slice( $log, 0, 50 ), false );
	if ( 'pass' === $kind || 'block' === $kind ) {
		$counts = get_option( 'aio_gate_counts', array() );
		$counts = is_array( $counts ) ? $counts : array();
		$counts[ $kind ]         = ( isset( $counts[ $kind ] ) ? (int) $counts[ $kind ] : 0 ) + 1;
		$counts[ $kind . '_at' ] = time();
		update_option( 'aio_gate_counts', $counts, false );
	}
}

/** 本文に入れた許可証（<!-- aio-permit:許可証 -->）を取り出す。 */
function aio_gate_token_in_content( $content ) {
	return preg_match( '/<!--\s*aio-permit:\s*(aio1\.[A-Za-z0-9_\-]+)\s*-->/', (string) $content, $m ) ? $m[1] : '';
}

function aio_gate_strip_token( $content ) {
	return trim( preg_replace( '/\s*<!--\s*aio-permit:\s*aio1\.[A-Za-z0-9_\-]+\s*-->\s*/', "\n", (string) $content ) );
}

/** 公開を止めて、次にやることを伝える。 */
function aio_gate_stop( $post_id, $reason ) {
	$message = sprintf(
		'AIオフィスの関所：この記事は公開できません（理由：%1$s）。作業票の検品に合格してから、article_job.py permit の出力（aio1. で始まる1行）を投稿に付け、もう一度公開してください。付け方は3つあります。どの接続でも使える方法：本文の末尾に「<!-- aio-permit:許可証 -->」を入れて保存してから公開する。REST API：「POST /wp-json/aio-gate/v1/permit」に post_id と token。WP-CLI：「wp aio-gate permit %2$s <許可証>」。関所を外す・止める・避ける操作はしません。作業票を使わない公開は、本人が管理画面から行います。',
		$reason,
		$post_id ? (int) $post_id : '<投稿ID>'
	);
	if ( defined( 'WP_CLI' ) && WP_CLI ) {
		WP_CLI::error( $message );
	}
	if ( defined( 'REST_REQUEST' ) && REST_REQUEST ) {
		wp_send_json(
			array(
				'code'    => 'aio_gate_blocked',
				'message' => $message,
				'data'    => array( 'status' => 403 ),
			),
			403
		);
	}
	wp_die( esc_html( $message ), 'AIオフィスの関所', array( 'response' => 403 ) );
}

/** 「公開・予約へ変える操作」か。公開済みの更新と、予約した記事の自動公開は対象外。 */
function aio_gate_is_new_publication( $new, $old ) {
	return in_array( $new, array( 'publish', 'future' ), true ) && ! in_array( $old, array( 'publish', 'future', 'private' ), true );
}

function aio_gate_note_pass( $post_id, $title, $route, $permit ) {
	global $aio_gate_passed;
	$aio_gate_passed[ (int) $post_id ] = true;
	update_post_meta(
		$post_id,
		'_aio_permit_used',
		wp_json_encode(
			array(
				'job_id' => $permit['job_id'],
				'at'     => gmdate( 'c' ),
				'route'  => $route,
			)
		)
	);
	aio_gate_log( 'pass', $post_id, $title, $route, '作業票 ' . $permit['job_id'] );
}

/** 関所の本体。保存の直前に、公開してよいかを確かめる。 */
function aio_gate_filter( $data, $postarr = array(), $unsanitized_postarr = array(), $update = false ) {
	$route = aio_gate_route();
	if ( '' === $route || ! aio_gate_enabled() || ! in_array( $data['post_type'], aio_gate_types(), true ) ) {
		return $data;
	}
	$post_id = isset( $postarr['ID'] ) ? (int) $postarr['ID'] : 0;
	$old     = $post_id ? (string) get_post_field( 'post_status', $post_id ) : 'new';
	if ( ! aio_gate_is_new_publication( $data['post_status'], $old ) ) {
		return $data;
	}
	global $aio_gate_request_token;
	$token = '';
	if ( isset( $postarr['meta_input'][ AIO_GATE_META ] ) ) {
		$token = $postarr['meta_input'][ AIO_GATE_META ];
	} elseif ( ! empty( $aio_gate_request_token ) ) {
		$token = $aio_gate_request_token;
	} elseif ( ! empty( $_SERVER['HTTP_X_AIO_PERMIT'] ) ) {
		$token = sanitize_text_field( wp_unslash( $_SERVER['HTTP_X_AIO_PERMIT'] ) );
	} elseif ( $post_id ) {
		$token = get_post_meta( $post_id, AIO_GATE_META, true );
	}
	$content = wp_unslash( $data['post_content'] );
	$inline  = aio_gate_token_in_content( $content );
	if ( '' !== $inline && ( '' === trim( (string) $token ) || ! aio_gate_verify( $token, $post_id )['ok'] ) ) {
		$token = $inline;
	}
	$title  = wp_unslash( $data['post_title'] );
	$result = $post_id ? aio_gate_verify( $token, $post_id ) : array(
		'ok'     => false,
		'reason' => '下書きを経ずに、いきなり公開しようとしています。下書きで保存し、作業票の検品に合格してから公開します',
	);
	if ( $result['ok'] ) {
		aio_gate_note_pass( $post_id, $title, $route, $result['permit'] );
		if ( '' !== $inline ) {
			update_post_meta( $post_id, AIO_GATE_META, $token );
			$data['post_content'] = wp_slash( aio_gate_strip_token( $content ) );
		}
		return $data;
	}
	aio_gate_log( 'block', $post_id, $title, $route, $result['reason'] );
	aio_gate_stop( $post_id, $result['reason'] );
	return $data;
}
add_filter( 'wp_insert_post_data', 'aio_gate_filter', 999, 4 );

/** 保存の関数を通らずに公開された場合（wp_publish_post など）の受け止め。公開前の状態へ戻して止める。 */
function aio_gate_backstop( $new, $old, $post ) {
	global $aio_gate_passed, $wpdb;
	$route = aio_gate_route();
	if ( '' === $route || ! aio_gate_enabled() || ! $post instanceof WP_Post || ! in_array( $post->post_type, aio_gate_types(), true ) ) {
		return;
	}
	if ( ! aio_gate_is_new_publication( $new, $old ) || ! empty( $aio_gate_passed[ $post->ID ] ) ) {
		return;
	}
	$result = aio_gate_verify( get_post_meta( $post->ID, AIO_GATE_META, true ), $post->ID );
	$inline = aio_gate_token_in_content( $post->post_content );
	if ( ! $result['ok'] && '' !== $inline ) {
		$result = aio_gate_verify( $inline, $post->ID );
		if ( $result['ok'] ) {
			update_post_meta( $post->ID, AIO_GATE_META, $inline );
			$wpdb->update( $wpdb->posts, array( 'post_content' => aio_gate_strip_token( $post->post_content ) ), array( 'ID' => $post->ID ) );
			clean_post_cache( $post->ID );
		}
	}
	if ( $result['ok'] ) {
		aio_gate_note_pass( $post->ID, $post->post_title, $route, $result['permit'] );
		return;
	}
	$back = in_array( $old, array( 'draft', 'pending' ), true ) ? $old : 'draft';
	$wpdb->update( $wpdb->posts, array( 'post_status' => $back ), array( 'ID' => $post->ID ) );
	clean_post_cache( $post->ID );
	aio_gate_log( 'block', $post->ID, $post->post_title, $route, $result['reason'] );
	aio_gate_stop( $post->ID, $result['reason'] );
}
add_action( 'transition_post_status', 'aio_gate_backstop', 1, 3 );

/** ふつうのプラグインとして入れた場合、AIの経路からの停止は受け付けない。止められるのは、管理画面にログインした人だけ。 */
function aio_gate_keep_active( $new, $old ) {
	$me = plugin_basename( __FILE__ );
	if ( '' !== aio_gate_route() && is_array( $old ) && is_array( $new ) && in_array( $me, $old, true ) && ! in_array( $me, $new, true ) ) {
		$new[] = $me;
		aio_gate_log( 'switch', 0, '', aio_gate_route(), '関所のプラグインを止める操作を受け付けなかった' );
	}
	return $new;
}
add_filter( 'pre_update_option_active_plugins', 'aio_gate_keep_active', 10, 2 );

/** REST APIの要求に aio_permit として添えられた許可証を覚えておく（公開の要求と同時に渡せるように）。 */
function aio_gate_capture( $response, $handler, $request ) {
	global $aio_gate_request_token;
	$token = $request->get_param( 'aio_permit' );
	if ( is_string( $token ) && '' !== trim( $token ) ) {
		$aio_gate_request_token = trim( $token );
	}
	return $response;
}
add_filter( 'rest_request_before_callbacks', 'aio_gate_capture', 10, 3 );

/** REST APIの窓口。サーバーに入れない接続でも、許可証を付ける・状態と記録を読むことができる。 */
function aio_gate_rest_routes() {
	register_rest_route(
		'aio-gate/v1',
		'/status',
		array(
			'methods'             => 'GET',
			'permission_callback' => '__return_true',
			'callback'            => 'aio_gate_rest_status',
		)
	);
	register_rest_route(
		'aio-gate/v1',
		'/permit',
		array(
			'methods'             => 'POST',
			'permission_callback' => function ( $request ) {
				return current_user_can( 'edit_post', (int) $request['post_id'] );
			},
			'callback'            => 'aio_gate_rest_permit',
			'args'                => array(
				'post_id' => array(
					'required' => true,
					'type'     => 'integer',
				),
				'token'   => array(
					'required' => true,
					'type'     => 'string',
				),
			),
		)
	);
}
add_action( 'rest_api_init', 'aio_gate_rest_routes' );

function aio_gate_rest_status() {
	$kinds = array(
		'pass'   => '通した',
		'block'  => '止めた',
		'switch' => '入・切',
	);
	$log   = get_option( 'aio_gate_log', array() );
	$rows  = array();
	foreach ( array_slice( is_array( $log ) ? $log : array(), 0, 20 ) as $row ) {
		$rows[] = array(
			'at'      => gmdate( 'c', (int) $row['at'] ),
			'result'  => isset( $kinds[ $row['kind'] ] ) ? $kinds[ $row['kind'] ] : $row['kind'],
			'post_id' => (int) $row['post_id'],
			'title'   => $row['title'],
			'route'   => aio_gate_route_label( $row['route'] ),
			'detail'  => $row['detail'],
		);
	}
	$counts = get_option( 'aio_gate_counts', array() );
	$counts = is_array( $counts ) ? $counts : array();
	$stamp  = function ( $key ) use ( $counts ) {
		return empty( $counts[ $key ] ) ? null : gmdate( 'c', (int) $counts[ $key ] );
	};
	$status = array(
		'gate'             => 'AIオフィスの関所',
		'version'          => AIO_GATE_VERSION,
		'enabled'          => aio_gate_enabled(),
		'state'            => aio_gate_enabled() ? '動いています' : '止まっています（本人が管理画面で止めた）',
		'blocked'          => isset( $counts['block'] ) ? (int) $counts['block'] : 0,
		'passed'           => isset( $counts['pass'] ) ? (int) $counts['pass'] : 0,
		'last_blocked_at'  => $stamp( 'block_at' ),
		'last_passed_at'   => $stamp( 'pass_at' ),
		'permit_max_hours' => AIO_GATE_MAX_AGE / HOUR_IN_SECONDS,
	);
	if ( ! current_user_can( 'edit_posts' ) ) {
		// 認証していない相手には、動いているかと件数だけを返す（投稿の題名や理由は返さない）。
		return rest_ensure_response( $status );
	}
	return rest_ensure_response(
		array_merge(
			$status,
			array(
				'site'       => aio_gate_host( home_url() ),
				'post_types' => aio_gate_types(),
				'log'        => $rows,
			)
		)
	);
}

function aio_gate_rest_permit( $request ) {
	$post = get_post( (int) $request['post_id'] );
	if ( ! $post || ! in_array( $post->post_type, aio_gate_types(), true ) ) {
		return new WP_Error( 'aio_gate_no_post', '投稿が見つかりません（ID ' . (int) $request['post_id'] . '）', array( 'status' => 404 ) );
	}
	$token  = trim( (string) $request['token'] );
	$result = aio_gate_verify( $token, $post->ID );
	if ( ! $result['ok'] ) {
		return new WP_Error( 'aio_gate_bad_permit', '許可証を付けられません（理由：' . $result['reason'] . '）', array( 'status' => 400 ) );
	}
	update_post_meta( $post->ID, AIO_GATE_META, $token );
	return rest_ensure_response(
		array(
			'ok'      => true,
			'post_id' => $post->ID,
			'job_id'  => $result['permit']['job_id'],
			'message' => '許可証を付けました。この投稿は公開できます。',
		)
	);
}

/** 関所の入・切は、管理画面にログインした管理者だけが変えられる。 */
function aio_gate_keep_switch( $new, $old ) {
	return ( '' === aio_gate_route() && current_user_can( 'manage_options' ) ) ? $new : $old;
}
add_filter( 'pre_update_option_aio_gate_enabled', 'aio_gate_keep_switch', 10, 2 );
if ( null === get_option( 'aio_gate_enabled', null ) ) {
	add_option( 'aio_gate_enabled', '1', '', false );
}

function aio_gate_admin_menu() {
	add_management_page( 'AIオフィスの関所', 'AIオフィスの関所', 'manage_options', 'aio-gate', 'aio_gate_admin_page' );
}
add_action( 'admin_menu', 'aio_gate_admin_menu' );

function aio_gate_admin_page() {
	if ( ! current_user_can( 'manage_options' ) ) {
		return;
	}
	if ( isset( $_POST['aio_gate_switch'] ) && check_admin_referer( 'aio_gate_switch' ) ) {
		$on = '1' === $_POST['aio_gate_switch'];
		update_option( 'aio_gate_enabled', $on ? '1' : '0', false );
		aio_gate_log( 'switch', 0, '', 'admin', $on ? '関所を動かした' : '関所を止めた' );
	}
	$on    = aio_gate_enabled();
	$log   = get_option( 'aio_gate_log', array() );
	$kinds = array(
		'pass'   => '通した',
		'block'  => '止めた',
		'switch' => '入・切',
	);
	echo '<div class="wrap"><h1>AIオフィスの関所</h1>';
	echo '<p>ブラウザでこの管理画面にログインした人以外（AIの連携、WordPress.com・Jetpackの連携、アプリケーションパスワード、XML-RPC、WP-CLI）から記事を公開・予約するとき、作業票の許可証がなければ止めます。スマホのWordPressアプリからの公開も止まります。この管理画面からの手動公開、公開済みの記事の更新、予約した記事の自動公開は止めません。</p>';
	echo '<p><strong>いまの状態：' . ( $on ? '動いています' : '止めています（許可証がなくても公開できます）' ) . '</strong>（版 ' . esc_html( AIO_GATE_VERSION ) . '）</p>';
	echo '<form method="post">';
	wp_nonce_field( 'aio_gate_switch' );
	echo '<input type="hidden" name="aio_gate_switch" value="' . ( $on ? '0' : '1' ) . '">';
	submit_button( $on ? '関所を止める' : '関所を動かす', $on ? 'secondary' : 'primary', 'submit', false );
	echo '</form><h2>最近の記録</h2>';
	if ( ! is_array( $log ) || ! $log ) {
		echo '<p>まだ記録がありません。</p></div>';
		return;
	}
	echo '<table class="widefat striped"><thead><tr><th>日時</th><th>結果</th><th>投稿</th><th>経路</th><th>内容</th></tr></thead><tbody>';
	foreach ( $log as $row ) {
		printf(
			'<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>',
			esc_html( wp_date( 'Y-m-d H:i', (int) $row['at'] ) ),
			esc_html( isset( $kinds[ $row['kind'] ] ) ? $kinds[ $row['kind'] ] : $row['kind'] ),
			$row['post_id'] ? esc_html( '#' . $row['post_id'] . ' ' . $row['title'] ) : '',
			esc_html( aio_gate_route_label( $row['route'] ) ),
			esc_html( $row['detail'] )
		);
	}
	echo '</tbody></table></div>';
}

if ( defined( 'WP_CLI' ) && WP_CLI ) {
	/**
	 * AIオフィスの関所（公開ゲート）。
	 */
	class AIO_Gate_CLI {

		/**
		 * 関所の状態と、最近の記録を表示します。
		 */
		public function status() {
			WP_CLI::line( 'AIオフィスの関所 ' . AIO_GATE_VERSION . '：' . ( aio_gate_enabled() ? '動いています' : '止まっています（本人が管理画面で止めた）' ) );
			WP_CLI::line( 'サイト：' . aio_gate_host( home_url() ) . '　対象：' . implode( '・', aio_gate_types() ) . '　許可証の期限：' . ( AIO_GATE_MAX_AGE / HOUR_IN_SECONDS ) . '時間' );
			$this->log( array(), array( 'n' => 5 ) );
		}

		/**
		 * 作業票の許可証を、投稿に付けます。
		 *
		 * ## OPTIONS
		 *
		 * <post_id>
		 * : 下書き保存した投稿のID。
		 *
		 * <token>
		 * : article_job.py permit が出した1行（aio1. で始まる）。
		 */
		public function permit( $args ) {
			list( $post_id, $token ) = $args;
			$post = get_post( (int) $post_id );
			if ( ! $post || ! in_array( $post->post_type, aio_gate_types(), true ) ) {
				WP_CLI::error( '投稿が見つかりません（ID ' . $post_id . '）' );
			}
			$result = aio_gate_verify( $token, $post->ID );
			if ( ! $result['ok'] ) {
				WP_CLI::error( '許可証を付けられません（理由：' . $result['reason'] . '）' );
			}
			update_post_meta( $post->ID, AIO_GATE_META, trim( $token ) );
			WP_CLI::success( '許可証を付けました（作業票 ' . $result['permit']['job_id'] . '）。この投稿は公開できます。' );
		}

		/**
		 * 投稿に付いている許可証を確かめます。
		 *
		 * ## OPTIONS
		 *
		 * <post_id>
		 * : 投稿のID。
		 */
		public function check( $args ) {
			$post_id = (int) $args[0];
			$result  = aio_gate_verify( get_post_meta( $post_id, AIO_GATE_META, true ), $post_id );
			if ( ! $result['ok'] ) {
				WP_CLI::error( 'この投稿は、まだ公開できません（理由：' . $result['reason'] . '）' );
			}
			WP_CLI::success( '許可証は有効です（作業票 ' . $result['permit']['job_id'] . '）。' );
		}

		/**
		 * 関所が通した・止めた記録を表示します。
		 *
		 * ## OPTIONS
		 *
		 * [--n=<n>]
		 * : 表示する件数。
		 * ---
		 * default: 20
		 * ---
		 */
		public function log( $args, $assoc_args ) {
			$log   = get_option( 'aio_gate_log', array() );
			$kinds = array(
				'pass'   => '通した',
				'block'  => '止めた',
				'switch' => '入・切',
			);
			if ( ! is_array( $log ) || ! $log ) {
				WP_CLI::line( '記録：まだありません' );
				return;
			}
			foreach ( array_slice( $log, 0, max( 1, (int) $assoc_args['n'] ) ) as $row ) {
				WP_CLI::line( sprintf( '%s　%s　#%d %s　%s　%s', wp_date( 'Y-m-d H:i', (int) $row['at'] ), isset( $kinds[ $row['kind'] ] ) ? $kinds[ $row['kind'] ] : $row['kind'], $row['post_id'], $row['title'], aio_gate_route_label( $row['route'] ), $row['detail'] ) );
			}
		}
	}
	WP_CLI::add_command( 'aio-gate', 'AIO_Gate_CLI' );
}
