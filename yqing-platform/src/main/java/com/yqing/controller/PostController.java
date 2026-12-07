package com.yqing.controller;

import com.yqing.common.Result;
import com.yqing.entity.CommunityPost;
import com.yqing.service.PostService;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import lombok.Data;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

/** 社区帖子：发布管线 / 广场 / 我的帖子 */
@RestController
@RequestMapping("/api/posts")
@Validated
public class PostController {

    private final PostService postService;

    public PostController(PostService postService) { this.postService = postService; }

    public record CreateReq(@NotBlank @Size(max = 100) String title,
                            @NotBlank @Size(max = 2000) String content) {}

    @PostMapping
    public Result<Map<String, Object>> create(@RequestBody @Validated CreateReq req,
                                              @RequestAttribute("username") String username) {
        return Result.ok(postService.create(username, req.title(), req.content()));
    }

    @GetMapping("/plaza")
    public Result<List<CommunityPost>> plaza() {
        return Result.ok(postService.plaza());
    }

    @GetMapping("/mine")
    public Result<List<CommunityPost>> mine(@RequestAttribute("username") String username) {
        return Result.ok(postService.mine(username));
    }
}
