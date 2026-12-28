import cv2
import numpy as np
import os
import time
from app.tools.utils import app_cache_path
from app.tools.log_config import get_logger
from app.chess.context import context as global_context
from app.chess.marker_detector import MarkerDetector
from dataclasses import dataclass
from enum import Enum, auto

logger = get_logger(__name__)


def map_grid_centers(x_array, y_array, width, height, pad=0):
    """把 800x900 画布上的 board_coords 映射到实际棋盘图像像素坐标。

    格点是 800x900 虚拟画布上的线性比例：x 按实际宽度、y 按实际高度线性缩放，
    再加边界填充偏移 ``pad``。返回 (x_centers, y_centers) 两个整数列表。
    """
    xs = [int(round(x / 800.0 * width)) + pad for x in x_array]
    ys = [int(round(y / 900.0 * height)) + pad for y in y_array]
    return xs, ys


class RecognitionErrorType(Enum):
    COVERED = auto()          # 动画遮挡
    LOW_CONFIDENCE = auto()   # 置信度低
    MARKER_MISSING = auto()   # 未检测到标记
    MASSIVE_CHANGE = auto()   # 巨大变化(可能是结算画面)
    UNKNOWN = auto()          # 未知错误

@dataclass
class RecognitionDetail:
    type: RecognitionErrorType
    position: tuple  # (row, col)
    message: str
    confidence: float = 0.0
    piece_type: str = None

class ChessRecognizer:
    def __init__(self, context=None):
        # 支持依赖注入，默认使用全局context
        self.context = context or global_context
        self.marker_detector = MarkerDetector()
        # 缓存上一帧的哈希和棋盘状态，用于增量识别
        self.last_grid_hashes = None
        self.last_board_array = None
        self.last_marker_coords = []  # 缓存标记位置

    def preprocess_image(self, img_origin, need_gray=True):
        # img = cv2.imread(img_path)  
        img_np = np.frombuffer(img_origin.bgra, np.uint8).reshape(img_origin.height, img_origin.width, 4)
        img_np = img_np[:, :, :3]  # 去掉 alpha 通道
        if img_np is None:  
            logger.error("npImage is None.")
            return  None, None 
        new_width = 800  
        scale_factor = new_width / img_np.shape[1]  # 注意使用宽度来计算缩放因子  
        new_height = int(img_np.shape[0] * scale_factor)  
        resized_img = cv2.resize(img_np, (new_width, new_height), interpolation=cv2.INTER_LANCZOS4)
        # cv2.imwrite('./chess_assistant/app/uploads/图像.png', resized_img)
        # print(f"图片宽高是:{img.shape[1]} x {img.shape[0]}")
        # 灰度化（网格识别路径不需要灰度图，跳过可省一次全图转换）
        gray = cv2.cvtColor(resized_img, cv2.COLOR_BGR2GRAY) if need_gray else None
        return resized_img, gray


    # 识别棋子
    def recognize_piece_from_circle(self, img, x_array, y_array):
        """
        识别棋子并确定其位置和类型
        Args:
            img: 原始图像
            x_array: 棋盘横线坐标数组
            y_array: 棋盘纵线坐标数组
        Returns:
            pieceArray: 9x10的二维数组，表示棋盘状态，每个位置存储棋子类型代号或"-"
            is_red: 是否为红方
        """
        # 预处理
        resized_img, gray = self.preprocess_image(img)
        width = resized_img.shape[1]
        maxRadius = int(width/9/2)  # 棋盘宽度除以9（横向最多9个棋子，再除2就是半径）
        minRadius = int(0.8 * width/9/2)
        minDist = int(0.8 * width/9)  # 棋子与棋子间距，最小就是2个半径
        # 检测圆形
        circles = cv2.HoughCircles(gray, cv2.HOUGH_GRADIENT, 1, minDist, 
                                  param1=50, param2=30, 
                                  minRadius=minRadius, maxRadius=maxRadius)
        if circles is not None:
            circles = np.round(circles[0, :]).astype("int")
            # 识别黑将并获取计算好坐标的棋盘数组
            pieceArray, is_red = self.recognize_black_king(circles, resized_img, x_array, y_array)
            logger.info(f"当前方为{'红方' if is_red else '黑方'}")
            # 识别所有棋子
            for i in range(len(pieceArray)):
                for j in range(len(pieceArray[0])):
                    if pieceArray[i][j] == '-':
                        continue
                    x, y, r = pieceArray[i][j]
                    piece_img = self.get_piece_image(resized_img, x, y, r)
                    piece_type, confidence = self.recognize_piece_type(piece_img)
                    # print(f"位置({j}, {i}) 识别为 {piece_type}")
                    if piece_type:
                        pieceArray[i][j] = piece_type
                    else:
                        pieceArray[i][j] = '-'
        else:
            pieceArray = [["-"] * len(x_array) for _ in range(len(y_array))]
        return pieceArray

    def recognize_piece_from_grid(self, img, x_array, y_array):
        """
        切割棋盘格点识别棋子，返回9x10棋盘数组和红黑方
        Args:
            img: 原始图像
            x_array: 棋盘横线坐标数组
            y_array: 棋盘纵线坐标数组
        Returns:
            (pieceArray, marker_coords, current_grid_hashes): 
                pieceArray: 9x10的二维数组
                marker_coords: 标记坐标 (由CNN识别的 '.' 类型)
                current_grid_hashes: 哈希
        """
        from app.tools.utils import compute_image_hash

        # 使用内部缓存
        last_grid_hashes = self.last_grid_hashes
        last_board_array = self.last_board_array
        last_marker_coords = self.last_marker_coords or []

        # 预处理
        resized_img, _ = self.preprocess_image(img, need_gray=False)
        resized_img = self._mask_hint_overlay(resized_img)

        # 边缘格（首末行/列）的棋子中心估计偏差最大，且裁剪会被图像边界截断，
        # 导致最左/最右兵卒经常漏识别。外扩填充边界并放大边缘裁剪半径，保证整圆入镜。
        pad = 48
        resized_img = cv2.copyMakeBorder(resized_img, pad, pad, pad, pad, cv2.BORDER_REPLICATE)

        # 奶油色圆盘掩码整图只算一次（cv2 位运算），供后续 90 格中心校正/弱格复投复用
        cream_mask = self._cream_mask(resized_img)

        # 固定坐标是按 800x900 画布标定的；这里按实际画布宽高换算。
        # 注意：必须用未填充的原始尺寸换算，再加 pad 偏移；若用填充后尺寸换算，
        # 格点会被整体拉伸（底排/右列偏移可达数十像素），导致大面积漏识别。
        h_res = resized_img.shape[0] - 2 * pad
        w_res = resized_img.shape[1] - 2 * pad
        # 格点坐标是 800x900 画布上的线性比例：直接按画布宽高线性映射到实际裁剪区。
        # 不再对纵坐标做“上下等边距”的特殊重排——当皮肤把棋盘偏移出经验带时，该重排
        # 会把底排整体上移十余像素，导致将帅/底排棋子被裁偏而判非法。
        x_centers, y_centers = map_grid_centers(x_array, y_array, w_res, h_res, pad)

        # 初始化结果数组
        pieceArray = [["-"] * len(x_array) for _ in range(len(y_array))]
        current_grid_hashes = [([None] * len(x_array)) for _ in range(len(y_array))]
        
        # CNN检测到的标记位置 (替代 marker_detector)
        marker_coords = []
        
        # 收集识别过程中的错误/警告
        details = []
        
        # 创建保存目录
        save_dir = app_cache_path("pieces")
        try:
            os.makedirs(save_dir, exist_ok=True)
        except OSError:
            # 如果无法创建目录，跳过保存调试图片
            save_dir = None
        
        # 准备批量识别
        crops = []
        positions = []  # 与 crops 对应，存 (i, j)
        conf_map = {}
        probs_map = {}
        cell_boxes = {}  # (i,j) -> (x1,y1,x2,y2,cut_radius) 供字色先验取像素
        
        # 增量缓存会把一次误判（漏子/错色）永久锁死：哈希不变就永远复用旧类别。
        # 每隔 4 秒强制全量重识别一次，让被锁死的错误有机会自愈。
        force_full = (time.time() - getattr(self, '_last_full_time', 0.0)) > 4.0
        if force_full:
            self._last_full_time = time.time()

        # 统计增量识别效果
        cached_count = 0
        predicted_count = 0
        
        for i in range(len(y_array)):
            for j in range(len(x_array)):
                center_x = x_centers[j]
                center_y = y_centers[i]
                # 左缘两列的标定中心与真实棋子中心常有 10~30px 偏差（皮肤/窗口边距差异），
                # 用棋子圆盘奶油色占比在 ±24px 内搜索最佳水平中心，避免最左兵卒漏识别。
                if j in (0, 1):
                    center_x = self._snap_edge_center(cream_mask, center_x, center_y)
                # 计算当前位置的切割半径
                if j == 0:
                    x_radius = (x_array[j+1] - x_array[j]) // 2
                elif j == len(x_array)-1:
                    x_radius = (x_array[j] - x_array[j-1]) // 2
                else:
                    x_radius = min((x_array[j] - x_array[j-1]) // 2, (x_array[j+1] - x_array[j]) // 2)
                if i == 0:
                    y_radius = (y_array[i+1] - y_array[i]) // 2
                elif i == len(y_array)-1:
                    y_radius = (y_array[i] - y_array[i-1]) // 2
                else:
                    y_radius = min((y_array[i] - y_array[i-1]) // 2, (y_array[i+1] - y_array[i]) // 2)
                cut_radius = int((x_radius + y_radius) // 2 * 0.95)
                # 不再放大边缘裁剪：区域已含完整圆盘，放大反而让棋子占画面比例
                # 低于训练分布（~75%），模型会把整圆读成空格标记 '.'。
                # 格点标定与真实棋子中心常差几个像素，偏心的裁剪会让模型把整圆
                # 读成空格/标记。用格内奶油色圆盘质心把裁剪中心重新对准棋子。
                center_x, center_y = self._disc_center(
                    cream_mask, center_x, center_y, int((x_radius + y_radius) // 2))
                adjusted_center_x = max(cut_radius, min(resized_img.shape[1] - 1 - cut_radius, center_x))
                adjusted_center_y = max(cut_radius, min(resized_img.shape[0] - 1 - cut_radius, center_y))
                x1 = adjusted_center_x - cut_radius
                y1 = adjusted_center_y - cut_radius
                x2 = adjusted_center_x + cut_radius
                y2 = adjusted_center_y + cut_radius
                piece_img = resized_img[y1:y2, x1:x2]
                cell_boxes[(i, j)] = (x1, y1, x2, y2, cut_radius)
                
                # 计算当前格子的哈希
                curr_hash = compute_image_hash(piece_img)
                current_grid_hashes[i][j] = curr_hash
                
                # 检查缓存命中
                is_hit = False
                if not force_full and last_grid_hashes and last_board_array and curr_hash:
                    last_h = last_grid_hashes[i][j]
                    if last_h == curr_hash:
                        pieceArray[i][j] = last_board_array[i][j]
                        # 如果上一帧该位置是标记，继续保留标记状态
                        if (i, j) in last_marker_coords:
                            marker_coords.append((i, j))
                        is_hit = True
                        cached_count += 1
                        conf_map[(i, j)] = 1.0
                
                # 未命中缓存，加入待识别队列
                if not is_hit:
                    crops.append(piece_img)
                    positions.append((i, j))
                    predicted_count += 1
        
        if crops:
            logger.debug(f"增量识别: 缓存命中 {cached_count} 格, 哈希变动(重算) {predicted_count} 格")
            batch_results = self.context.piece_recognizer.recognize_batch(crops)
            for idx, res in enumerate(batch_results):
                i, j = positions[idx]
                if res is None:
                    details.append(RecognitionDetail(
                        type=RecognitionErrorType.UNKNOWN,
                        position=(i, j),
                        message=f"批量识别失败: 结果为None at ({i},{j})",
                        confidence=0.0
                    ))
                    continue
                    
                piece_type = res['class_name']
                confidence = res['confidence']
                conf_map[(i, j)] = confidence
                probs_map[(i, j)] = res.get('probs')
                
                if piece_type and confidence > 0.6:
                    if piece_type == 'covered':
                        details.append(RecognitionDetail(
                            type=RecognitionErrorType.COVERED,
                            position=(i, j),
                            message=f"动画遮挡 at ({i},{j})",
                            confidence=confidence,
                            piece_type=piece_type
                        ))
                        # 动画遮挡时不更新棋盘状态,保留'-'
                        continue
                    
                    # 检测标记：模型识别为 '.' 的位置
                    if piece_type == '.':
                        marker_coords.append((i, j))
                        logger.debug(f"CNN检测到标记 at ({i+1}, {j+1}) conf={confidence:.2f}")  # 1-indexed for readability
                        pieceArray[i][j] = '-'  # 标记位置的棋子标记为空
                    else:
                        pieceArray[i][j] = piece_type
                        # 调试：显示非标记的识别结果，帮助排查漏检
                        # print(f"Debug - CNN识别 ({i+1}, {j+1}): {piece_type} conf={confidence:.2f}")
                else:
                    # 低置信度：记录错误但仍填入预测结果 (Best Guess)
                    details.append(RecognitionDetail(
                        type=RecognitionErrorType.LOW_CONFIDENCE,
                        position=(i, j),
                        message=f"低置信度 at ({i},{j}): {piece_type} - {confidence:.2f}",
                        confidence=confidence,
                        piece_type=piece_type
                    ))
                    # 仍然填入预测结果,避免棋盘破洞
                    if piece_type and piece_type not in ['covered', '.']:
                        pieceArray[i][j] = piece_type
                    elif piece_type == '.' and probs_map.get((i, j)):
                        # 低置信度判成空格标记、但格内确有圆盘：取概率最高的非空类别，
                        # 避免边缘/偏心裁剪把真实棋子丢成空格。
                        box = cell_boxes.get((i, j))
                        if box:
                            x1, y1, x2, y2, _ = box
                            win = cream_mask[y1:y2, x1:x2]
                            if win.size and cv2.countNonZero(win) / float(win.size) > 0.15:
                                probs = probs_map[(i, j)]
                                class_map = self.context.piece_recognizer.class_map
                                for k in sorted(range(len(probs)), key=lambda t: -probs[t]):
                                    cand = class_map[str(k)]
                                    if cand and cand not in ('-', '.', 'covered'):
                                        pieceArray[i][j] = cand
                                        break
        else:
            # 全部命中缓存
            # print("Debug - 全局缓存命中，跳过CNN识别")
            pass

        # 集成复投：中心裁剪判成空格/标记或低置信的格，用四个 ±6px 偏移裁剪再投一次。
        # 边角格裁剪常带入外框弧线导致整圆被读空，偏移裁剪能避开干扰，多数决补回棋子。
        weak = []
        for i in range(len(pieceArray)):
            for j in range(len(pieceArray[0])):
                if (i, j) not in cell_boxes:
                    continue
                if not (pieceArray[i][j] in ('-', '.') or conf_map.get((i, j), 1.0) < 0.65):
                    continue
                x1, y1, x2, y2, _ = cell_boxes[(i, j)]
                win = cream_mask[y1:y2, x1:x2]
                if win.size and cv2.countNonZero(win) / float(win.size) > 0.15:
                    weak.append((i, j))
        if weak:
            extra_crops, extra_pos = [], []
            for (i, j) in weak:
                x1, y1, x2, y2, _ = cell_boxes[(i, j)]
                cx, cy, r = (x1 + x2) // 2, (y1 + y2) // 2, (x2 - x1) // 2
                for dx, dy in ((-6, 0), (6, 0), (0, -6), (0, 6)):
                    X1, Y1 = max(0, cx + dx - r), max(0, cy + dy - r)
                    X2, Y2 = min(resized_img.shape[1], cx + dx + r), min(resized_img.shape[0], cy + dy + r)
                    if X2 - X1 >= 2 * r - 2 and Y2 - Y1 >= 2 * r - 2:
                        extra_crops.append(resized_img[Y1:Y2, X1:X2])
                        extra_pos.append((i, j))
            if extra_crops:
                tally, best_res = {}, {}
                for pos, res in zip(extra_pos, self.context.piece_recognizer.recognize_batch(extra_crops)):
                    if not res:
                        continue
                    cls = res.get('class_name')
                    if not cls or cls in ('-', '.', 'covered'):
                        continue
                    tally.setdefault(pos, {})
                    tally[pos][cls] = tally[pos].get(cls, 0) + 1
                    if cls not in best_res.get(pos, {}) or res.get('confidence', 0) > best_res[pos][cls].get('confidence', 0):
                        best_res.setdefault(pos, {})[cls] = res
                for pos, votes in tally.items():
                    winner = max(votes, key=votes.get)
                    if votes[winner] >= 2:
                        i, j = pos
                        pieceArray[i][j] = winner
                        conf_map[pos] = max(0.7, conf_map.get(pos, 0.0))
                        br = best_res.get(pos, {}).get(winner)
                        if br and br.get('probs'):
                            probs_map[pos] = br['probs']
                        details.append(RecognitionDetail(
                            type=RecognitionErrorType.LOW_CONFIDENCE,
                            position=pos,
                            message=f"偏移集成复投: -> {winner} ({votes[winner]}/4) at ({i},{j})",
                            confidence=conf_map[pos],
                            piece_type=winner
                        ))

        # 将帅唯一性与九宫约束：选中光环等 UI 特效可能把普通子误判成将帅，
        # 被拒绝的格子回退到概率最高的非将帅类别，避免整盘被判非法/结算。
        # 字色先验：深红皮肤下模型的红/黑判断会逐帧翻转，但棋子字色像素分离度极高
        # （红字 red≈0.13-0.27、黑字 dark≈0.09-0.27），用像素证据纠正颜色位。
        pieceArray = self._apply_color_prior(pieceArray, resized_img, cell_boxes)
        # 几何非法位置（士/象/兵出现在规则不可能到达的格）必为误判，直接清空，
        # 避免增量缓存把一次误判锁死成永久非法局面。
        pieceArray = self._sanitize_positions(pieceArray, probs_map, details)
        pieceArray = self._sanitize_kings(pieceArray, conf_map, probs_map, details)
        pieceArray = self._sanitize_counts(pieceArray, conf_map, probs_map, details)

        # 检查是否无标记 (新增 MARKER_MISSING 检测)
        if not marker_coords:
            details.append(RecognitionDetail(
                type=RecognitionErrorType.MARKER_MISSING,
                position=(-1, -1),
                message=f"未检测到标记 (Hash变动: {predicted_count}格)",
                confidence=1.0
            ))
        
        # 检查是否巨大变化 (可能是结算画面)。首帧没有上一帧基线，全量识别不算巨大变化。
        if predicted_count > 45 and self.last_grid_hashes is not None and not force_full:
            details.append(RecognitionDetail(
                type=RecognitionErrorType.MASSIVE_CHANGE,
                position=(-1, -1),
                message=f"巨大变化 ({predicted_count}格)",
                confidence=1.0
            ))

        # 打印时转换为 1-indexed 方便阅读
        display_coords = [(r+1, c+1) for r, c in marker_coords]
        logger.info(f"检测到 {len(marker_coords)} 个标记--------------------------------------{display_coords}")
        
        # 更新内部缓存
        self.last_grid_hashes = current_grid_hashes
        self.last_board_array = pieceArray
        self.last_marker_coords = marker_coords  # 缓存标记位置
        
        return pieceArray, marker_coords, current_grid_hashes, details

    KING_CLASSES = ('k', 'K')
    PALACE_ROWS = (0, 1, 2, 7, 8, 9)
    PALACE_COLS = (3, 4, 5)

    def reset_cache(self):
        """Clear incremental cache so every cell is re-predicted next frame."""
        self.last_grid_hashes = None
        self.last_board_array = None
        self.last_marker_coords = None

    @staticmethod
    def _cream_mask(img):
        """Build the uint8 (0/255) mask of 'cream disc' pixels in one cv2 pass.

        Equivalent to ``(r>200)&(g>185)&(b>140)&(r-b>40)&(g-b>25)`` on a BGR image.
        """
        b, g, r = cv2.split(img)
        mask = cv2.inRange(r, 201, 255)
        mask = cv2.bitwise_and(mask, cv2.inRange(g, 186, 255))
        mask = cv2.bitwise_and(mask, cv2.inRange(b, 141, 255))
        mask = cv2.bitwise_and(mask, cv2.inRange(cv2.subtract(r, b), 41, 255))
        mask = cv2.bitwise_and(mask, cv2.inRange(cv2.subtract(g, b), 26, 255))
        return mask

    @staticmethod
    def _disc_center(cream_mask, cx, cy, half, max_shift=12):
        """Recenter a cell crop on the cream disc centroid (clamped small shift).

        ``cream_mask`` is the uint8 mask from :meth:`_cream_mask` for the whole
        board image (computed once per frame instead of once per cell).
        """
        h, w = cream_mask.shape[:2]
        y1, y2 = max(0, cy - half), min(h, cy + half)
        x1, x2 = max(0, cx - half), min(w, cx + half)
        if y2 - y1 < 10 or x2 - x1 < 10:
            return cx, cy
        win = cream_mask[y1:y2, x1:x2]
        frac = cv2.countNonZero(win) / float(win.size)
        if not (0.08 < frac < 0.75):
            return cx, cy
        ys, xs = np.nonzero(win)
        dx = float(xs.mean()) + x1 - cx
        dy = float(ys.mean()) + y1 - cy
        dx = max(-max_shift, min(max_shift, dx))
        dy = max(-max_shift, min(max_shift, dy))
        return int(round(cx + dx)), int(round(cy + dy))

    @staticmethod
    def _snap_edge_center(cream_mask, cx, cy, span=24, step=8, half=30):
        """Pick the horizontal offset whose window holds the most disc-cream pixels."""
        h, w = cream_mask.shape[:2]
        y1, y2 = max(0, cy - half), min(h, cy + half)
        best_cx, best_score = cx, -1.0
        for dx in range(-span, span + 1, step):
            x1, x2 = max(0, cx + dx - half), min(w, cx + dx + half)
            if x2 - x1 < 10 or y2 - y1 < 10:
                continue
            win = cream_mask[y1:y2, x1:x2]
            score = cv2.countNonZero(win) / float(win.size)
            if score > best_score:
                best_score, best_cx = score, cx + dx
        return best_cx if best_score > 0.10 else cx

    def _mask_hint_overlay(self, img):
        """JJ draws green move-hint dots and bright pink/red rings when a piece
        is selected; they cover discs and empty points and wreck classification.
        Replace those saturated hint colors with a local background estimate."""
        b, g, r = cv2.split(img)
        green = cv2.bitwise_and(
            cv2.inRange(g, 141, 255),
            cv2.bitwise_and(cv2.inRange(cv2.subtract(g, r), 51, 255),
                            cv2.inRange(cv2.subtract(g, b), 41, 255)))
        pink = cv2.bitwise_and(
            cv2.inRange(r, 191, 255),
            cv2.bitwise_and(cv2.inRange(cv2.subtract(r, g), 71, 255),
                            cv2.bitwise_and(cv2.inRange(b, 61, 255),
                                            cv2.inRange(g, 51, 255))))
        mask = cv2.bitwise_or(green, pink)
        if cv2.countNonZero(mask) < 20:
            return img
        # 全分辨率 medianBlur(31) 单帧约 40–50 ms；缩到 1/4 做中值再放大回去，
        # 覆盖半径相近但快一个数量级（被替换的只是小块提示点/提示圈）。
        h, w = img.shape[:2]
        small = cv2.resize(img, (max(1, w // 4), max(1, h // 4)), interpolation=cv2.INTER_AREA)
        bg_small = cv2.medianBlur(small, 9)
        bg = cv2.resize(bg_small, (w, h), interpolation=cv2.INTER_LINEAR)
        out = img.copy()
        cv2.copyTo(bg, mask, out)
        return out

    def scene_has_pieces(self, img):
        """True when the captured scene actually contains board/piece colors.
        Used to reject all-empty recognitions on garbage frames (wrong region,
        occlusion) so they cannot latch the settlement state."""
        try:
            arr = np.frombuffer(img.bgra, np.uint8).reshape(img.height, img.width, 4)[:, :, :3].astype(int)
        except Exception:
            return False
        b, g, r = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
        cream = ((r > 200) & (g > 180) & (b > 140) & (r > b + 40)).mean()
        wood = ((r > 150) & (r < 235) & (g > 110) & (g < 200) & (b > 60) & (b < 160) & (r > g + 15) & (g > b + 15)).mean()
        maroon = ((r < 140) & (g < 95) & (r > g + 12)).mean()
        return float(cream + wood + maroon) > 0.06

    def _apply_color_prior(self, pieceArray, resized_img, cell_boxes):
        """Correct red/black case using glyph pixel color, which separates cleanly
        on dark skins where the CNN color decision flips frame to frame."""
        import numpy as np
        for (i, j), box in cell_boxes.items():
            cls = pieceArray[i][j]
            if cls in ('-', '.', 'covered') or not cls:
                continue
            x1, y1, x2, y2, radius = box
            cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
            r_in = max(8, int(radius * 0.6))
            crop = resized_img[max(0, cy - r_in):cy + r_in, max(0, cx - r_in):cx + r_in]
            if crop.size == 0:
                continue
            px = crop.astype(int)
            b, g, r = px[:, :, 0], px[:, :, 1], px[:, :, 2]
            red = float(((r > 140) & (r - g > 60) & (r - b > 50)).mean())
            dark = float(((r < 100) & (g < 90) & (b < 90)).mean())
            if red > 0.06 and red > 1.5 * dark:
                pieceArray[i][j] = cls.upper()
            elif dark > 0.05 and dark > 1.5 * red:
                pieceArray[i][j] = cls.lower()
        return pieceArray

    def _sanitize_positions(self, pieceArray, probs_map, details):
        """Drop pieces sitting on rule-impossible squares (advisor/bishop/pawn/king
        geometry). Such readings are always misrecognitions; keeping them locks the
        board into a permanent illegal state via the incremental cache."""
        rows = len(pieceArray)
        cols = len(pieceArray[0]) if rows else 0
        kings = [(i, j) for i in range(rows) for j in range(cols)
                 if pieceArray[i][j] in ('k', 'K')]
        if len(kings) != 2:
            return pieceArray
        red_bottom = None
        for (i, j) in kings:
            if pieceArray[i][j] == 'K':
                red_bottom = i > 4
        if red_bottom is None:
            return pieceArray
        for i in range(rows):
            for j in range(cols):
                cls = pieceArray[i][j]
                if cls in ('-', '.', 'covered') or not cls:
                    continue
                base = cls.lower()
                is_red = cls.isupper()
                ok = True
                if base in ('a', 'k'):
                    ok = j in (3, 4, 5) and (i >= 7 if is_red == red_bottom else i <= 2)
                elif base == 'b':
                    # 象只能落在本方半区的 0/2/4 或 5/7/9 行（斜走两步的奇偶格），
                    # 用 i<=4 / i>=5 会放行第 1/3 行等非法点，导致非法局面死循环。
                    ok = i in ((5, 7, 9) if is_red == red_bottom else (0, 2, 4)) and j in (0, 2, 4, 6, 8)
                elif base == 'p':
                    ok = (i <= 6 if is_red == red_bottom else i >= 3)
                if not ok:
                    # 回退到概率最高且几何合法的类别，避免直接把真实棋子丢成空格
                    replacement = '-'
                    probs = probs_map.get((i, j))
                    if probs:
                        class_map = self.context.piece_recognizer.class_map
                        order = sorted(range(len(probs)), key=lambda k: -probs[k])
                        for k in order:
                            cand = class_map[str(k)]
                            if not cand or cand in ('-', '.', 'covered', 'k', 'K'):
                                continue
                            cb = cand.lower()
                            cr = cand.isupper()
                            if cb in ('a',):
                                cok = j in (3, 4, 5) and (i >= 7 if cr == red_bottom else i <= 2)
                            elif cb == 'b':
                                cok = i in ((5, 7, 9) if cr == red_bottom else (0, 2, 4)) and j in (0, 2, 4, 6, 8)
                            elif cb == 'p':
                                cok = (i <= 6 if cr == red_bottom else i >= 3)
                            else:
                                cok = True
                            if cok:
                                replacement = cand
                                break
                    details.append(RecognitionDetail(
                        type=RecognitionErrorType.LOW_CONFIDENCE,
                        position=(i, j),
                        message=f"几何非法位置回退: {cls} -> {replacement} at ({i},{j})",
                        confidence=0.0,
                        piece_type=cls
                    ))
                    pieceArray[i][j] = replacement
        return pieceArray

    def _sanitize_kings(self, pieceArray, conf_map, probs_map, details):
        """Enforce one king per side inside a palace; reclassify rejected cells
        to their best non-king class so highlight rings cannot fake a king."""
        rows = len(pieceArray)
        cols = len(pieceArray[0]) if rows else 0
        class_map = self.context.piece_recognizer.class_map
        for king in self.KING_CLASSES:
            cells = [(i, j) for i in range(rows) for j in range(cols)
                     if pieceArray[i][j] == king]
            if not cells:
                continue
            valid = [p for p in cells
                     if p[1] in self.PALACE_COLS and p[0] in self.PALACE_ROWS]
            if valid:
                valid.sort(key=lambda p: -conf_map.get(p, 1.0))
                keep = valid[0]
                rejected = [p for p in cells if p != keep]
            else:
                rejected = cells
            for (i, j) in rejected:
                probs = probs_map.get((i, j))
                new_class, new_conf = '-', 0.0
                if probs:
                    best_idx, best_p = -1, -1.0
                    for idx, p in enumerate(probs):
                        cls = class_map[str(idx)]
                        if cls in self.KING_CLASSES or cls in ('.', 'covered'):
                            continue
                        # highlight rings do not change piece color: keep the
                        # rejected king's side (or empty) as fallback candidates
                        if cls != '-' and cls.islower() != king.islower():
                            continue
                        if p > best_p:
                            best_idx, best_p = idx, p
                    if best_idx >= 0:
                        new_class = class_map[str(best_idx)]
                        new_conf = float(best_p)
                pieceArray[i][j] = new_class
                details.append(RecognitionDetail(
                    type=RecognitionErrorType.LOW_CONFIDENCE,
                    position=(i, j),
                    message=f"king fallback {king}->{new_class} at ({i},{j})",
                    confidence=new_conf,
                    piece_type=new_class
                ))
        return pieceArray

    MAX_COUNTS = {'r': 2, 'n': 2, 'b': 2, 'a': 2, 'k': 1, 'c': 2, 'p': 5,
                  'R': 2, 'N': 2, 'B': 2, 'A': 2, 'K': 1, 'C': 2, 'P': 5}

    def _sanitize_counts(self, pieceArray, conf_map, probs_map, details):
        """Cap each piece class at its legal maximum; reclassify the least
        confident excess cells to their best still-legal alternative class."""
        rows = len(pieceArray)
        cols = len(pieceArray[0]) if rows else 0
        class_map = self.context.piece_recognizer.class_map
        counts = {}
        where = {}
        for i in range(rows):
            for j in range(cols):
                c = pieceArray[i][j]
                if c == '-':
                    continue
                counts[c] = counts.get(c, 0) + 1
                where.setdefault(c, []).append((i, j))
        for cls in list(counts):
            over = counts[cls] - self.MAX_COUNTS.get(cls, 0)
            if over <= 0:
                continue
            cells = sorted(where[cls], key=lambda p: conf_map.get(p, 1.0))
            for (i, j) in cells[:over]:
                probs = probs_map.get((i, j))
                new, best_p = '-', -1.0
                if probs:
                    for idx, p in enumerate(probs):
                        c2 = class_map[str(idx)]
                        if c2 in ('.', 'covered', '-'):
                            continue
                        if counts.get(c2, 0) >= self.MAX_COUNTS.get(c2, 0):
                            continue
                        if p > best_p:
                            new, best_p = c2, float(p)
                pieceArray[i][j] = new
                counts[cls] -= 1
                if new != '-':
                    counts[new] = counts.get(new, 0) + 1
                details.append(RecognitionDetail(
                    type=RecognitionErrorType.LOW_CONFIDENCE,
                    position=(i, j),
                    message=f"count fallback {cls}->{new} at ({i},{j})",
                    confidence=best_p if best_p > 0 else 0.0,
                    piece_type=new
                ))
        return pieceArray

    # 计算棋子坐标
    def get_piece_position(self, point, x_array, y_array):
        """
        根据像素坐标计算棋盘格点坐标
        Args:
            point: 棋子中心坐标
            x_array: 棋盘横线坐标数组
            y_array: 棋盘纵线坐标数组
        Returns:
            (board_x, board_y): 棋盘格点坐标
        """
        distances = [abs(point[0] - x) for x in x_array]
        board_x = distances.index(min(distances))
        distances = [abs(point[1] - y) for y in y_array]
        board_y = distances.index(min(distances))
        return board_x, board_y

    # 圆形轮廓转棋子图片
    def get_piece_image(self, img, x, y, r):
        """
        根据圆心和半径获取棋子图像
        Args:
            img: 原始图像
            x: 圆心x坐标
            y: 圆心y坐标
            r: 半径
        Returns:
            piece_img: 棋子图像
        """
        x1, y1, x2, y2 = x - r, y - r, x + r, y + r
        if x1 < 0: x1 = 0
        if y1 < 0: y1 = 0
        if x2 >= img.shape[1]: x2 = img.shape[1] - 1
        if y2 >= img.shape[0]: y2 = img.shape[0] - 1
        return img[y1:y2+1, x1:x2+1]

    # 计算棋子9x10坐标,单独识别将
    def recognize_black_king(self, circles, img, x_array, y_array):
        # 初始化棋盘数组和is_red
        pieceArray = [["-"] * len(x_array) for _ in range(len(y_array))]
        is_red = False  # 默认值设为False
        # 计算所有棋子的棋盘坐标
        for x, y, r in circles:
            board_x, board_y = self.get_piece_position((x, y), x_array, y_array)
            # 存储棋子的原始信息到对应位置
            pieceArray[board_y][board_x] = (x, y, r)
        # 在上下两个九宫格内寻找黑将
        upper_palace_king = None  # 上方九宫格黑将位置
        lower_palace_king = None  # 下方九宫格黑将位置
        # 检查上方九宫格
        for i in range(3):  # 上方九宫格是前3行
            for j in range(3, 6):  # 上方九宫格是中间3列
                if pieceArray[i][j] == '-':
                    continue
                x, y, r = pieceArray[i][j]
                piece_img = self.get_piece_image(img, x, y, r)
                # 使用recognize_piece_type识别棋子类型
                piece_type = self.recognize_piece_type(piece_img)
                if piece_type is None:
                    logger.warning(f"无法识别棋子: {piece_img}")
                    continue
                if piece_type == 'k':  # 如果是黑将
                    upper_palace_king = (j, i)
                    break
            if upper_palace_king:
                break
        # 检查下方九宫格
        for i in range(7, 10):  # 下方九宫格是后3行
            for j in range(3, 6):  # 下方九宫格是中间3列
                if pieceArray[i][j] == '-':
                    continue
                x, y, r = pieceArray[i][j]
                piece_img = self.get_piece_image(img, x, y, r)
                # 使用recognize_piece_type识别棋子类型
                piece_type = self.recognize_piece_type(piece_img)
                if piece_type is None:
                    logger.warning(f"无法识别棋子: {piece_img}")
                    continue
                if piece_type == 'k':  # 如果是黑将
                    lower_palace_king = (j, i)
                    break
            if lower_palace_king:
                break
        # 根据黑将位置判断红黑方
        # 如果上方九宫格有黑将，说明红方在下方
        # 如果下方九宫格有黑将，说明红方在上方
        if upper_palace_king:
            is_red = True  # 红方在下方
            # print(f"检测到黑将在上方九宫格，位置: {upper_palace_king}")
        elif lower_palace_king:
            is_red = False  # 红方在上方
            # print(f"检测到黑将在下方九宫格，位置: {lower_palace_king}")
        else:
            is_red = False  # 设置默认值
        return pieceArray, is_red

    def recognize_piece_type(self, piece_img):
        """
        识别棋子类型
        :param piece_img: 棋子图片
        :return: 棋子类型, 置信度或None
        """
        try:
            result = self.context.piece_recognizer.recognize_from_array(piece_img)
            if result is None:
                return None
            return result['class_name'], result['confidence']
        except Exception as e:
            logger.error(f"棋子识别过程中出错: {e}")
            return None

