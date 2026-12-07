package com.yqing.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.yqing.entity.CommunityPost;
import com.yqing.mapper.PostMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;

import java.time.LocalDateTime;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 社区发帖管线（清源社区）：发帖即审。
 *
 * 复用 TicketService.submit 的检测-建单链路（一次编排，两个业务后果）：
 *   normal      → 无工单 → PUBLISHED（立即可见）
 *   风险动机     → 建审核工单 → PENDING_REVIEW（暂存不可见，复核定生死）
 *   unclear/引擎故障 → 转人工工单 → PENDING_REVIEW
 * 帖子的最终可见性由人工复核决定（CONFIRM→驳回 / FALSE_ALARM→放行），
 * 联动逻辑在 TicketService.review（审核闭环延伸到社区内容）。
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class PostService {

    private final TicketService ticketService;
    private final PostMapper postMapper;

    /** 发帖 → AI 初筛 → 路由 */
    public Map<String, Object> create(String author, String title, String content) {
        Map<String, Object> r = ticketService.submit(content, "community");

        CommunityPost p = new CommunityPost();
        p.setAuthor(author);
        p.setTitle(title);
        p.setContent(content);
        Object cid = r.get("contentId");
        if (cid instanceof Number n) p.setContentId(n.longValue());

        String ticketStatus = String.valueOf(r.getOrDefault("ticketStatus", ""));
        String postStatus = PostPolicy.postStatus(ticketStatus);
        String userHint = PostPolicy.userHint(ticketStatus);
        if (PostPolicy.PUBLISHED.equals(postStatus)) {
            p.setPublishedAt(LocalDateTime.now());
        }
        p.setStatus(postStatus);
        postMapper.insert(p);

        Map<String, Object> out = new LinkedHashMap<>(r);
        out.put("postStatus", postStatus);
        out.put("userHint", userHint);
        return out;
    }

    /** 广场：仅已发布 */
    public List<CommunityPost> plaza() {
        return postMapper.selectList(new LambdaQueryWrapper<CommunityPost>()
                .eq(CommunityPost::getStatus, "PUBLISHED")
                .orderByDesc(CommunityPost::getPublishedAt)
                .last("limit 50"));
    }

    /** 我的帖子（作者视角看状态） */
    public List<CommunityPost> mine(String author) {
        return postMapper.selectList(new LambdaQueryWrapper<CommunityPost>()
                .eq(CommunityPost::getAuthor, author)
                .orderByDesc(CommunityPost::getId)
                .last("limit 50"));
    }
}
